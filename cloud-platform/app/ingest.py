# -*- coding: utf-8 -*-
"""遥测入库入口，被 HTTP 与 MQTT 通道共用。"""
from services import process_telemetry


def process(payload: dict, device, db) -> dict:
    return process_telemetry(db, device, payload)
