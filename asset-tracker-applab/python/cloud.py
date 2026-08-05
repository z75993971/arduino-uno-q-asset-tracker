# -*- coding: utf-8 -*-
"""云端上报、持久化 outbox 和远程配置。"""

import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


class CloudReporter:
    def __init__(self, cfg):
        self.root_cfg = cfg or {}
        self.cfg = self.root_cfg.get("cloud", {})
        self.device_id = self.root_cfg.get("device", {}).get("id", "unknown")
        self.mqtt_cfg = self.cfg.get("mqtt", {})
        self.http_endpoint = self.cfg.get("http_endpoint") or self._derive_endpoint()
        self.token = self.cfg.get("api_token", "")
        self._mqtt = None
        self._enabled = False
        self._lock = threading.RLock()
        self.outbox_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "outbox.json")
        self.max_outbox = int(self.root_cfg.get("offline_queue", {}).get("max_items", 5000))
        if self.mqtt_cfg.get("enabled") and self.mqtt_cfg.get("broker"):
            self._init_mqtt()

    def _derive_endpoint(self):
        base = self.cfg.get("http_base", "")
        if not base:
            return ""
        return base.rstrip("/") + "/api/ingest"

    def _init_mqtt(self):
        try:
            import paho.mqtt.client as mqtt
            broker = self.mqtt_cfg["broker"]
            parsed = urllib.parse.urlparse(broker if "://" in broker else "tcp://" + broker)
            self._mqtt = mqtt.Client()
            username = self.mqtt_cfg.get("username")
            if username:
                self._mqtt.username_pw_set(username, self.mqtt_cfg.get("password"))
            self._mqtt.connect(parsed.hostname, parsed.port or 1883, keepalive=60)
            self._mqtt.loop_start()
            self._enabled = True
            print(f"[cloud] MQTT 已连接 {broker}")
        except Exception as e:
            print(f"[cloud] MQTT 初始化失败，将用 HTTP 兜底: {e}")
            self._enabled = False

    def _read_outbox(self):
        try:
            with open(self.outbox_path, "r", encoding="utf-8") as f:
                value = json.load(f)
            return value if isinstance(value, list) else []
        except Exception:
            return []

    def _write_outbox(self, items):
        os.makedirs(os.path.dirname(self.outbox_path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".outbox-", dir=os.path.dirname(self.outbox_path))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(items[-self.max_outbox:], f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.outbox_path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _enqueue(self, telemetry):
        items = self._read_outbox()
        items.append(telemetry)
        self._write_outbox(items[-self.max_outbox:])

    def publish(self, telemetry):
        with self._lock:
            self._enqueue(telemetry)
            self.flush()
            return not any(item.get("event_id") == telemetry.get("event_id") for item in self._read_outbox())

    def flush(self):
        with self._lock:
            items = self._read_outbox()
            batch_size = min(20, max(1, int(self.root_cfg.get("offline_queue", {}).get("flush_batch_size", 20))))
            for item in items[:batch_size]:
                if self._send_once(item):
                    items.remove(item)
                else:
                    print("[cloud] 补发失败，保留在 outbox")
                    break
            self._write_outbox(items)

    def _send_once(self, telemetry):
        if self._enabled and self._mqtt:
            topic = f"{self.mqtt_cfg.get('topic_prefix', 'assets')}/{self.device_id}/telemetry"
            try:
                info = self._mqtt.publish(topic, json.dumps(telemetry), qos=1)
                if getattr(info, "rc", 1) == 0:
                    info.wait_for_publish(timeout=10)
                    if getattr(info, "is_published", lambda: False)():
                        return True
            except Exception as e:
                print(f"[cloud] MQTT 发布失败: {e}")
        return bool(self.http_endpoint and self._http_post(telemetry))

    def _http_post(self, telemetry):
        try:
            req = urllib.request.Request(self.http_endpoint, data=json.dumps(telemetry).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"}, method="POST")
            with urllib.request.urlopen(req, timeout=10) as response:
                return 200 <= response.status < 300
        except urllib.error.HTTPError as e:
            try:
                detail = e.read().decode("utf-8", errors="replace")
            except Exception:
                detail = ""
            print(f"[cloud] HTTP 上报失败: HTTP {e.code} {detail[:1000]}")
            return False
        except Exception as e:
            print(f"[cloud] HTTP 上报失败: {e}")
            return False

    def fetch_remote_config(self):
        endpoint = self._config_endpoint()
        if not endpoint:
            return None
        try:
            req = urllib.request.Request(endpoint, headers={"Authorization": f"Bearer {self.token}"})
            with urllib.request.urlopen(req, timeout=10) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as e:
            print(f"[cloud] 拉取远程配置失败: {e}")
            return None

    def ack_remote_config(self, version, success, message=""):
        endpoint = self._config_endpoint() + "/ack"
        try:
            req = urllib.request.Request(endpoint, data=json.dumps({"version": version, "success": success, "message": message}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"}, method="POST")
            with urllib.request.urlopen(req, timeout=10) as response:
                return 200 <= response.status < 300
        except Exception as e:
            print(f"[cloud] 远程配置确认失败: {e}")
            return False

    def _config_endpoint(self):
        explicit = self.root_cfg.get("remote_config", {}).get("endpoint", "")
        if explicit:
            return explicit.rstrip("/")
        if self.http_endpoint.endswith("/api/ingest"):
            return self.http_endpoint[:-len("/api/ingest")] + f"/api/devices/{urllib.parse.quote(self.device_id)}/config"
        return self.cfg.get("config_endpoint", "")
