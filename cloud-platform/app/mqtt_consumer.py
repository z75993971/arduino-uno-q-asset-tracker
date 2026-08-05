# -*- coding: utf-8 -*-
"""可选 MQTT 消费者：订阅 assets/+/telemetry，转发到 ingest。"""
import os
import json
import threading
from db import SessionLocal
from models import Device
from ingest import process


def _on_message(client, userdata, msg):
    try:
        payload = json.loads(msg.payload)
        did = payload.get("device_id")
        db = SessionLocal()
        dev = db.query(Device).filter(Device.id == did).first()
        if dev:
            process(payload, dev, db)
        db.close()
    except Exception as e:
        print("[mqtt] 处理失败:", e)


def start():
    url = os.getenv("MQTT_URL")
    if not url:
        return
    import paho.mqtt.client as mqtt

    host = url.split("//")[-1].split(":")[0]
    port = int((url.split(":")[-1] or 1883))
    c = mqtt.Client()
    c.on_message = _on_message
    try:
        c.connect(host, port, keepalive=60)
        c.subscribe("assets/+/telemetry")
        threading.Thread(target=c.loop_forever, daemon=True).start()
        print(f"[mqtt] 消费者已启动 {url}")
    except Exception as e:
        print(f"[mqtt] 连接失败: {e}")
