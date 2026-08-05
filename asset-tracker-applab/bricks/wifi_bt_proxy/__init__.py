"""
wifi_bt_proxy —— 主应用容器侧 Python 接口
==========================================

本模块由 App Lab orchestrator 在**主应用容器**里执行（不是 companion 容器）。
它封装对 companion 容器 HTTP 服务（brick_compose.yaml 定义的 wifi_bt_proxy）的调用。

官方架构铁律（docs.arduino.cc 原文）：
  "The orchestrator executes the custom brick's Python code (in __init__.py)
   within the main application's container, NOT inside the custom Docker
   containers ... your Python code must communicate with the containerized
   service over the virtual Docker Compose network using a network API ...
   You can reach the service using the service name defined in your
   brick_compose.yaml (e.g., my_service) as the hostname."

因此这里只用标准库 urllib 经服务名 http://wifi_bt_proxy:9876 访问 companion，
不依赖任何宿主机系统调用。

可在 python/main.py 中这样使用：
    from wifi_bt_proxy import available, scan_wifi, scan_bt
    if available():
        aps = scan_wifi()
"""

import json
import os
import urllib.request
import urllib.error

SERVICE_NAME = "wifi_bt_proxy"
DEFAULT_PORT = "9876"


def _base_url() -> str:
    port = os.environ.get("PROXY_PORT", DEFAULT_PORT)
    return f"http://{SERVICE_NAME}:{port}"


def available() -> bool:
    """companion 代理是否可达。"""
    try:
        with urllib.request.urlopen(_base_url() + "/health", timeout=2.0) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
            return bool(data.get("ok"))
    except Exception:
        return False


def scan_wifi() -> list:
    """返回 WiFi AP 列表（字段结构与 scanner.py 一致）。"""
    try:
        with urllib.request.urlopen(_base_url() + "/scan/wifi", timeout=15.0) as r:
            return json.loads(r.read().decode("utf-8", "replace")).get("aps", [])
    except Exception:
        return []


def scan_bt() -> list:
    """返回蓝牙设备列表（字段结构与 scanner.py 一致）。"""
    try:
        with urllib.request.urlopen(_base_url() + "/scan/bt", timeout=15.0) as r:
            return json.loads(r.read().decode("utf-8", "replace")).get("devices", [])
    except Exception:
        return []
