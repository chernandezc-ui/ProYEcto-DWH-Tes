"""
runner/runner.py
=================
Proceso separado del web server. Ejecuta corridas ETL de forma controlada.

Arranque:
    python runner/runner.py

O en producción con supervisord / Windows Service.

Ciclo principal:
  1. Espera un comando PENDIENTE en Control.Comando_Ejecucion (poll cada 5s)
  2. Intenta adquirir el lock de Control.Bloqueo_Ejecucion
  3. Si adquiere el lock:
       a. Marca la corrida como EJECUTANDO
       b. Llama a ejecutor.ejecutar_corrida() (bloquea hasta que termina)
       c. Libera el lock
  4. Si no adquiere el lock: espera el siguiente ciclo
  5. Implementa retry: si la corrida falló y max_reintentos > intentos actuales,
     encola un nuevo comando REINTENTAR

Señales de parada:
  - SIGINT (Ctrl+C): termina de forma limpia
  - Archivo runner.stop en el directorio runner/: parada suave entre ciclos
"""

from __future__ import annotations

import os
import signal
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

_DIR_BACKEND = Path(__file__).resolve().parent.parent
if str(_DIR_BACKEND) not in sys.path:
    sys.path.insert(0, str(_DIR_BACKEND))

from nucleo.conexion import obtener_engine
from nucleo.etl_argumentos import serializar_comentario_etl
from nucleo.logging import configurar_logging, obtener_logger
from nucleo.settings import settings
import repositorios.repo_corridas as r_corrida
import repositorios.repo_locks as r_lock
import repositorios.repo_comandos as r_cmd
import repositorios.repo_programaciones as r_prog
from runner.ejecutor import ejecutar_corrida

configurar_logging()
log = obtener_logger("runner")

_STOP_FILE    = Path(__file__).parent / "runner.stop"
_POLL_COLA_COMANDOS_SEG   = 1      # Segundos entre polls (antes 5s)
_POLL_PROGRAMACIONES_SEG  = 30     # Intervalo de revisión de Control.Programacion_ETL
_LOCK_TTL_VENCIMIENTO_SEG = 120    # Segundos antes de considerar lock muerto

_continuar = True

def _detener(sig, frame):  # type: ignore
    global _continuar
    log.info("[RUNNER] Señal de parada recibida.")
    _continuar = False

signal.signal(signal.SIGINT,  _detener)
signal.signal(signal.SIGTERM, _detener)


def _dormir_interrumpible(segundos: int) -> bool:
    """Duerme en pasos de 1s; retorna False si se solicitó parada durante la espera."""
    fin = time.monotonic() + max(0, segundos)
    while _continuar and not _STOP_FILE.exists() and time.monotonic() < fin:
        time.sleep(min(1.0, max(0.0, fin - time.monotonic())))
    return _continuar and not _STOP_FILE.exists()


def _asegurar_reglas_semilla() -> None:
    """Siembra en Config.Parametros_Pipeline las reglas faltantes (solo inserta, no sobreescribe)."""
    dir_etl = _DIR_BACKEND.parent / "ETL"
    if not (dir_etl / "config" / "reglas.py").is_file():
        return
    if str(dir_etl) not in sys.path:
        sys.path.insert(0, str(dir_etl))
    try:
        from config import reglas as reglas_etl
        insertados = reglas_etl.sembrar(obtener_engine())
        if insertados:
            log.info("[RUNNER] Reglas de negocio sembradas automáticamente: %d", insertados)
    except Exception as exc:
        log.warning("[RUNNER] No se pudo verificar/sembrar reglas semilla al inicio: %s", exc)


def _procesar_programaciones_vencidas() -> None:
    """Encola corridas para programaciones activas cuya Proxima_Ejecucion_UTC venció."""
    try:
        vencidas = r_prog.listar_vencidas()
    except Exception as exc:
        log.warning("[RUNNER] Error consultando programaciones vencidas: %s", exc)
        return
    for prog in vencidas:
        if prog.get("evitar_solapamiento") and r_lock.lock_activo() is not None:
            continue
        id_corrida = str(uuid.uuid4())
        comentario = serializar_comentario_etl(
            comentario_usuario=f"Programación automática #{prog['id_programacion']}: {prog['nombre']}",
            modo_ejecucion=prog["modo_ejecucion"],
            facts=prog["facts"] or None,
            incluir_dependencias=prog["incluir_dependencias"],
            refrescar_gold=prog["refrescar_gold"],
            forzar_relectura_bronce=prog["forzar_relectura"],
        )
        proxima = r_prog._calcular_proxima_utc(
            True,
            prog["tipo_frecuencia"],
            prog.get("hora_ejecucion"),
            prog.get("intervalo_horas"),
            prog.get("zona_horaria"),
            prog.get("dias_semana"),
        )
        try:
            r_corrida.insertar_corrida(
                id_corrida=id_corrida,
                iniciado_por="scheduler",
                comentario=comentario,
                max_reintentos=prog["max_reintentos"],
                timeout_segundos=prog["timeout_seg"],
            )
            r_cmd.encolar_comando(
                id_corrida=id_corrida,
                iniciado_por="scheduler",
                tipo_comando="INICIAR",
                comentario=comentario,
                max_reintentos=prog["max_reintentos"],
                timeout_seg=prog["timeout_seg"],
            )
            r_prog.marcar_disparo(prog["id_programacion"], id_corrida, "PENDIENTE", proxima_utc=proxima)
            log.info("[RUNNER] Programación #%d encolada (%s)", prog["id_programacion"], id_corrida)
        except Exception:
            log.exception("[RUNNER] Error al encolar programación #%d", prog["id_programacion"])


def _procesar_comando(cmd: dict) -> None:
    """
    Ejecuta un comando tomado de la cola.
    Gestiona el ciclo completo: lock → ejecución → retry → liberación.
    """
    id_corrida   = cmd["ID_Corrida"]
    id_comando   = cmd["ID_Comando"]
    iniciado_por = cmd["Iniciado_Por"]
    comentario   = cmd.get("Comentario")
    max_ret      = int(cmd["Max_Reintentos"] or 0)
    timeout      = int(cmd["Timeout_Seg"]    or 3600)

    log.info("[RUNNER] Tomando comando", extra={
        "id_corrida": id_corrida, "id_comando": id_comando
    })

    # ── Lock de concurrencia ──────────────────────────────────────────────────
    if not r_lock.adquirir_lock(id_corrida, timeout_lock_seg=_LOCK_TTL_VENCIMIENTO_SEG):
        bloqueo = r_lock.lock_activo()
        log.warning("[RUNNER] No se pudo adquirir lock — otra corrida en ejecución",
                    extra={"bloqueo": bloqueo})
        r_cmd.marcar_comando(id_comando, "ERROR_COLA", "Lock ocupado por otra corrida.")
        r_corrida.actualizar_estado_corrida(id_corrida, "ERROR",
                                     "No se pudo adquirir lock de ejecución.")
        return

    try:
        r_cmd.marcar_comando(id_comando, "PROCESANDO")
        estado = ejecutar_corrida(
            id_corrida=id_corrida,
            iniciado_por=iniciado_por,
            comentario=comentario,
            timeout_segundos=timeout,
        )
    finally:
        r_lock.liberar_lock(id_corrida)

    r_cmd.marcar_comando(id_comando, "PROCESADO")

    # ── Retry automático ──────────────────────────────────────────────────────
    if estado == "ERROR" and max_ret > 0:
        corrida = r_corrida.obtener_corrida(id_corrida)
        intento_actual = max(1, corrida.get("intento_numero", 1) if corrida else 1)
        if intento_actual <= max_ret:
            # Backoff exponencial antes del reintento: 30s, 60s, 120s, ... máx 5 min
            backoff_seg = min(30 * (2 ** max(0, intento_actual - 1)), 300)
            log.info("[RUNNER] Reintento en %ds (intento %d)", backoff_seg, intento_actual + 1)
            if not _dormir_interrumpible(backoff_seg):
                log.info("[RUNNER] Reintento cancelado por parada solicitada.")
                return
            # UUID limpio: Control.Corrida.ID_Corrida es VARCHAR(36)
            nuevo_id = str(uuid.uuid4())
            log.info("[RUNNER] Encolando reintento",
                     extra={"id_corrida_anterior": id_corrida, "id_corrida": nuevo_id, "intento": intento_actual + 1})
            comentario_reintento = (corrida or {}).get("comentario") or comentario
            try:
                r_corrida.insertar_corrida(
                    id_corrida=nuevo_id,
                    iniciado_por=iniciado_por,
                    comentario=comentario_reintento,
                    max_reintentos=max_ret - 1,
                    timeout_segundos=timeout,
                )
                r_cmd.encolar_comando(
                    id_corrida=nuevo_id,
                    iniciado_por=iniciado_por,
                    tipo_comando="REINTENTAR",
                    comentario=comentario_reintento,
                    max_reintentos=max_ret - 1,
                    timeout_seg=timeout,
                )
            except Exception:
                log.exception("[RUNNER] No se pudo encolar reintento")


def _limpiar_corridas_huerfanas() -> None:
    """Marca como TIMEOUT las corridas que quedaron en EJECUTANDO sin heartbeat válido."""
    try:
        activas = r_corrida.listar_corridas(solo_activas=True)
        ahora = datetime.now()
        for c in activas:
            if c.get("estado") != "EJECUTANDO":
                continue
            heartbeat = c.get("heartbeat_ultimo")
            if heartbeat is None or (ahora - heartbeat).total_seconds() > _LOCK_TTL_VENCIMIENTO_SEG:
                id_c = c["id_corrida"]
                r_corrida.actualizar_estado_corrida(
                    id_c, "TIMEOUT",
                    "Corrida huérfana detectada al reiniciar el runner."
                )
                log.warning("[RUNNER] Corrida huérfana marcada TIMEOUT", extra={"id_corrida": id_c})
    except Exception as exc:
        log.error("[RUNNER] Error limpiando corridas huérfanas", extra={"error": str(exc)})


def _ciclo_principal() -> None:
    log.info("[RUNNER] Iniciando. PID=%d", os.getpid())

    _asegurar_reglas_semilla()
    _limpiar_corridas_huerfanas()
    errores_poll_consecutivos = 0
    ultimo_check_prog = 0.0

    while _continuar:
        # Parada suave vía archivo sentinel
        if _STOP_FILE.exists():
            log.info("[RUNNER] Archivo runner.stop detectado. Deteniendo.")
            _STOP_FILE.unlink(missing_ok=True)
            break

        ahora_mono = time.monotonic()
        if ahora_mono - ultimo_check_prog >= _POLL_PROGRAMACIONES_SEG:
            ultimo_check_prog = ahora_mono
            _procesar_programaciones_vencidas()

        try:
            cmd = r_cmd.tomar_comando_pendiente()
            errores_poll_consecutivos = 0
        except Exception as exc:
            errores_poll_consecutivos += 1
            espera_seg = min(5 * errores_poll_consecutivos, 30)
            log.warning(
                "[RUNNER] Error consultando cola de comandos (reintento en %ds)",
                espera_seg,
                extra={"error": str(exc), "errores_consecutivos": errores_poll_consecutivos},
            )
            time.sleep(espera_seg)
            continue

        if cmd is None:
            time.sleep(_POLL_COLA_COMANDOS_SEG)
            continue

        try:
            _procesar_comando(cmd)
        except Exception:
            log.exception("[RUNNER] Error inesperado procesando comando",
                          extra={"cmd": cmd})
            r_cmd.marcar_comando(
                int(cmd.get("ID_Comando", -1)),
                "ERROR_COLA",
                "Excepción inesperada en el runner.",
            )

    log.info("[RUNNER] Terminado limpiamente.")


if __name__ == "__main__":
    _ciclo_principal()
