#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wifi_bt_proxy —— Custom Brick 的 companion 容器服务
====================================================

运行在 Arduino App Lab 的 companion Docker 容器内。该容器通过 brick_compose.yaml
把**宿主机**的 /run/dbus 与 /run/udev 挂载进来，因此本进程可以直接调用宿主机的
NetworkManager（WiFi）与 BlueZ（蓝牙）的 D-Bus 接口。

对外以 HTTP 暴露（默认 9876）：
  GET /health      -> {"ok": true, "service": "wifi-bt-proxy"}
  GET /scan/wifi   -> {"aps": [...], "ok": true}
  GET /scan/bt     -> {"devices": [...], "ok": true}

主应用容器（python/scanner.py 的 HostProxyBackend 或 bricks/wifi_bt_proxy/__init__.py）
以服务名 http://wifi_bt_proxy:9876 访问本服务。

为什么不用 nmcli/bluetoothctl：
  这些工具默认不在 slim 镜像里，需要额外 apt 安装。而 NetworkManager/BlueZ 本身
  通过 D-Bus 通信，本进程只需纯 Python 的 jeepney 连上宿主 system bus 即可，
  轻量、无需编译、无需 apt。

注意：本文件运行在 companion 容器，依赖 jeepney（在 brick_compose.yaml 的
command 里 pip 安装）。返回字段刻意与 python/scanner.py 的 DbusBackend 保持一致，
以便主应用无差别消费。

参考官方文档：https://docs.arduino.cc/software/app-lab/bricks/custom-bricks
"""

from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse, parse_qs

# 指向宿主机的 system bus socket（由 brick_compose.yaml 挂载进容器）
os.environ["DBUS_SYSTEM_BUS_ADDRESS"] = "unix:path=/run/dbus/system_bus_socket"

try:
    from jeepney import new_method_call, DBusAddress
    from jeepney.io.blocking import open_dbus_connection
    JEEPNEY_OK = True
    JEEPNEY_ERROR = ""
except Exception as _exc:  # pragma: no cover
    JEEPNEY_OK = False
    JEEPNEY_ERROR = str(_exc)

NM = "org.freedesktop.NetworkManager"
BLUEZ = "org.bluez"


# ── 与主应用 scanner.py 一致的字段工具 ────────────────────────────────

def _quality_to_dbm(q: int) -> int:
    """NetworkManager 信号质量(0-100) 近似换算成 dBm。"""
    return max(-100, min(-30, int(q / 2 - 100)))


def _freq_to_channel(f: int) -> int:
    if 2412 <= f <= 2484:
        return (f - 2407) // 5
    if 5180 <= f <= 5825:
        return (f - 5000) // 5
    return 0


def _get_band(f: int) -> str:
    if f >= 5000:
        return "5GHz"
    if f >= 2400:
        return "2.4GHz"
    return "未知"


def _security(flags: int, wpa: int, rsn: int) -> str:
    if rsn or wpa:
        return "WPA/WPA2"
    if flags & 0x1:  # NM_802_11_AP_FLAGS_PRIVACY（WEP）
        return "WEP"
    return "Open"


_UUID_MAP = {
    "00001101-0000-1000-8000-00805f9b34fb": "Serial Port (SPP)",
    "00001103-0000-1000-8000-00805f9b34fb": "Dial-Up Networking",
    "00001105-0000-1000-8000-00805f9b34fb": "OBEX Object Push",
    "00001106-0000-1000-8000-00805f9b34fb": "OBEX File Transfer",
    "00001108-0000-1000-8000-00805f9b34fb": "Headset (HSP)",
    "0000110a-0000-1000-8000-00805f9b34fb": "Audio Source",
    "0000110b-0000-1000-8000-00805f9b34fb": "Audio Sink (A2DP)",
    "0000110c-0000-1000-8000-00805f9b34fb": "AVRCP Target",
    "0000110d-0000-1000-8000-00805f9b34fb": "A2DP Source",
    "00001112-0000-1000-8000-00805f9b34fb": "Headset AG (HFP)",
    "0000111e-0000-1000-8000-00805f9b34fb": "Hands-Free",
    "0000111f-0000-1000-8000-00805f9b34fb": "Hands-Free AG (HFP)",
    "0000112f-0000-1000-8000-00805f9b34fb": "SIM Access",
    "00001800-0000-1000-8000-00805f9b34fb": "Generic Access",
    "00001801-0000-1000-8000-00805f9b34fb": "Generic Attribute",
    "0000180a-0000-1000-8000-00805f9b34fb": "Device Information",
    "0000180f-0000-1000-8000-00805f9b34fb": "Battery Service",
    "0000180d-0000-1000-8000-00805f9b34fb": "Heart Rate",
    "00001809-0000-1000-8000-00805f9b34fb": "Health Thermometer",
    "00001802-0000-1000-8000-00805f9b34fb": "Immediate Alert",
    "00001803-0000-1000-8000-00805f9b34fb": "Link Loss",
    "0000fe9f-0000-1000-8000-00805f9b34fb": "Xiaomi Mibeacon",
    "0000feb3-0000-1000-8000-00805f9b34fb": "Xiaomi",
    "0000fe95-0000-1000-8000-00805f9b34fb": "Xiaomi",
    "0000fee7-0000-1000-8000-00805f9b34fb": "Nordic UART (BLE)",
    "0000fee0-0000-1000-8000-00805f9b34fb": "Nordic UART (BLE)",
}


def _uuid_to_name(uuid: str) -> str:
    ul = uuid.lower().replace("-", "")
    for k, v in _UUID_MAP.items():
        if k.lower().replace("-", "") == ul:
            return v
    for k, v in _UUID_MAP.items():
        if k[:8].lower() == ul[:8]:
            return v
    return "Unknown Service"


def _deduplicate(items: List[Dict], key: str) -> List[Dict]:
    seen = set()
    result = []
    for item in items:
        val = item.get(key)
        if val and val not in seen:
            seen.add(val)
            result.append(item)
    return result


def _unwrap(v):
    """递归解包 jeepney 对「嵌套 variant」的 (signature, value) 表示。

    顶层单个 `Get`(返回 `v`) 会被 jeepney 自动解包为裸值；但 `GetManagedObjects`
    返回的 a{oa{sa{sv}}} 里，结构体内部的 variant 不会被递归解包，每个属性值
    保留成 (signature, value) 形式的元组。这里统一解掉，主逻辑即可按裸值处理。
    """
    # (签名, 值) 形式的 variant —— 签名首字符是 D-Bus 类型码（字母）
    if isinstance(v, tuple) and len(v) == 2 and isinstance(v[0], str) \
            and v[0] and v[0][0].isalpha():
        return _unwrap(v[1])
    if isinstance(v, tuple):
        return tuple(_unwrap(x) for x in v)
    if isinstance(v, list):
        return [_unwrap(x) for x in v]
    if isinstance(v, dict):
        return {k: _unwrap(x) for k, x in v.items()}
    return v


# ── D-Bus 连接与调用 ──────────────────────────────────────────────────
# 注意：ThreadingHTTPServer 每个请求都在独立线程处理。jeepney 的阻塞 D-Bus 连接
# 不是线程安全的，也不能在进程里长期复用（空闲后会被 D-Bus daemon 断开或进入
# 异常状态）。因此每个线程持有自己独立的连接，相当于每个 HTTP 请求一条连接。

_dbus_local = threading.local()


def _get_conn():
    conn = getattr(_dbus_local, "conn", None)
    if conn is None:
        conn = open_dbus_connection(bus="SYSTEM")
        _dbus_local.conn = conn
    return conn


def _call(path: str, interface: str, bus_name: str,
          method: str, signature: str = "", body: tuple = ()):
    target = DBusAddress(path, interface=interface, bus_name=bus_name)
    msg = new_method_call(target, method, signature, body)
    return _get_conn().send_and_get_reply(msg)


def _get_property(path: str, iface: str, bus_name: str, prop: str):
    reply = _call(path, "org.freedesktop.DBus.Properties", bus_name,
                  "Get", "ss", (iface, prop))
    # `Get` 返回 variant，顶层通常被 jeepney 解包成裸值，但某些版本/类型仍会保留
    # (签名, 值) 元组；统一用 _unwrap 兜底，确保后续判断正确。
    return _unwrap(reply.body[0])


# ── WiFi 扫描（宿主 NetworkManager）────────────────────────────────────

def scan_wifi(wait: float = 4.0) -> List[Dict]:
    if not JEEPNEY_OK:
        return []
    aps: List[Dict] = []
    try:
        devices = _call("/org/freedesktop/NetworkManager",
                        "org.freedesktop.NetworkManager", NM,
                        "GetDevices").body[0]
    except Exception as exc:
        print(f"[proxy/wifi] GetDevices 失败: {exc}")
        return []

    wifi_dev = None
    print(f"[proxy/wifi] 发现 {len(devices)} 个 NetworkManager 设备")
    for dev_path in devices:
        try:
            dtype = _get_property(
                dev_path, "org.freedesktop.NetworkManager.Device",
                NM, "DeviceType")
            print(f"[proxy/wifi] 设备 {dev_path} DeviceType={dtype} (type={type(dtype).__name__})")
            if dtype == 2:  # NM_DEVICE_TYPE_WIFI
                wifi_dev = dev_path
                break
        except Exception:
            continue
    if not wifi_dev:
        print("[proxy/wifi] 未找到 DeviceType==2 的 WiFi 设备")
        return []

    # 当前连接的 AP 路径，用于给 "in_use" 打标（不是每个 AP 的 Mode 都等于 2）
    active_ap_path = ""
    try:
        active_ap_path = _get_property(
            wifi_dev, "org.freedesktop.NetworkManager.Device.Wireless",
            NM, "ActiveAccessPoint")
    except Exception:
        pass

    try:
        _call(wifi_dev, "org.freedesktop.NetworkManager.Device.Wireless",
              NM, "RequestScan", "a{sv}", ({},))
        print(f"[proxy/wifi] RequestScan 已发送，等待 {wait}s")
    except Exception as exc:
        print(f"[proxy/wifi] RequestScan 提示: {exc}")
    time.sleep(wait)

    try:
        ap_paths = _call(wifi_dev,
                         "org.freedesktop.NetworkManager.Device.Wireless",
                         NM, "GetAllAccessPoints").body[0]
        print(f"[proxy/wifi] GetAllAccessPoints 返回 {len(ap_paths)} 个 AP 路径")
    except Exception as exc:
        print(f"[proxy/wifi] GetAllAccessPoints 失败: {exc}")
        return []

    for ap_path in ap_paths:
        try:
            ap = _read_ap(ap_path, active_ap_path)
            if ap and ap["bssid"]:
                aps.append(ap)
        except Exception as exc:
            print(f"[proxy/wifi] 解析 AP {ap_path} 失败: {exc}")
    return aps


def _read_ap(ap_path: str, active_ap_path: str = "") -> Optional[Dict]:
    iface = "org.freedesktop.NetworkManager.AccessPoint"
    raw_ssid = _get_property(ap_path, iface, NM, "Ssid")
    if isinstance(raw_ssid, (bytes, bytearray)):
        try:
            ssid = bytes(raw_ssid).decode("utf-8", "replace")
        except Exception:
            ssid = "(隐藏网络)"
    elif isinstance(raw_ssid, str):
        ssid = raw_ssid
    else:
        ssid = "(隐藏网络)"
    if not ssid.strip():
        ssid = "(隐藏网络)"

    bssid = _get_property(ap_path, iface, NM, "HwAddress") or ""
    strength = int(_get_property(ap_path, iface, NM, "Strength") or 0)
    freq = int(_get_property(ap_path, iface, NM, "Frequency") or 0)
    flags = int(_get_property(ap_path, iface, NM, "Flags") or 0)
    wpa = int(_get_property(ap_path, iface, NM, "WpaFlags") or 0)
    rsn = int(_get_property(ap_path, iface, NM, "RsnFlags") or 0)
    mode = int(_get_property(ap_path, iface, NM, "Mode") or 0)

    return {
        "bssid": bssid.upper() if bssid else "",
        "ssid": ssid,
        "channel": _freq_to_channel(freq),
        "frequency": freq,
        "band": _get_band(freq),
        "signal_quality": strength,
        "signal_dbm": _quality_to_dbm(strength),
        "security": _security(flags, wpa, rsn),
        "in_use": (ap_path == active_ap_path),
    }


# ── 蓝牙扫描（宿主 BlueZ）──────────────────────────────────────────────

def scan_ble(wait: float = 8.0) -> List[Dict]:
    if not JEEPNEY_OK:
        return []
    try:
        objects = _get_managed_objects()
    except Exception as exc:
        print(f"[proxy/ble] GetManagedObjects 失败: {exc}")
        return []

    adapter_path = None
    for path, ifaces in objects.items():
        if "org.bluez.Adapter1" in ifaces:
            adapter_path = path
            break
    if not adapter_path:
        return []

    try:
        _call(adapter_path, "org.freedesktop.DBus.Properties", BLUEZ,
              "Set", "ssv", ("org.bluez.Adapter1", "Powered", ('b', True)))
    except Exception as exc:
        print(f"[proxy/ble] 上电提示: {exc}")

    try:
        _call(adapter_path, "org.bluez.Adapter1", BLUEZ, "StartDiscovery")
    except Exception as exc:
        print(f"[proxy/ble] StartDiscovery 提示: {exc}")
    time.sleep(wait)

    try:
        objects = _get_managed_objects()
    except Exception:
        pass

    devices: List[Dict] = []
    for path, ifaces in objects.items():
        if "org.bluez.Device1" not in ifaces:
            continue
        try:
            dev = _read_device(ifaces["org.bluez.Device1"])
            if dev and dev["mac"]:
                devices.append(dev)
        except Exception as exc:
            print(f"[proxy/ble] 解析设备 {path} 失败: {exc}")

    try:
        _call(adapter_path, "org.bluez.Adapter1", BLUEZ, "StopDiscovery")
    except Exception:
        pass

    devices = _deduplicate(devices, key="mac")
    devices.sort(key=lambda d: d.get("rssi") or -200, reverse=True)
    return devices


def _get_managed_objects() -> Dict:
    reply = _call("/", "org.freedesktop.DBus.ObjectManager",
                 BLUEZ, "GetManagedObjects")
    return reply.body[0]


def _read_device(props: Dict) -> Optional[Dict]:
    props = _unwrap(props)
    mac = props.get("Address")
    if not mac:
        return None
    name = props.get("Name") or props.get("Alias") or "(未知设备)"
    rssi = props.get("RSSI")
    uuids = props.get("UUIDs") or []
    paired = bool(props.get("Paired", False))
    connected = bool(props.get("Connected", False))
    trusted = bool(props.get("Trusted", False))
    serv = props.get("ServiceData") or {}
    mfr = props.get("ManufacturerData") or {}

    services = []
    for u in uuids:
        services.append({"uuid": u, "name": _uuid_to_name(u), "channel": None})

    return {
        "mac": mac.upper(),
        "name": name,
        "rssi": int(rssi) if rssi is not None else None,
        "type": "BLE" if (serv or any(k.startswith("0000") for k in uuids)) else "BR/EDR",
        "paired": paired, "trusted": trusted, "connected": connected,
        "uuids": uuids,
        "services": services,
        "service_data": {k: _bytes_to_hex(v) for k, v in serv.items()},
        "manufacturer": {str(k): _bytes_to_hex(v) for k, v in mfr.items()},
    }


def _bytes_to_hex(b) -> str:
    if isinstance(b, (bytes, bytearray)):
        return b.hex()
    return str(b)


# ── NVM 持久化（历史轨迹存到主机挂载目录，重传项目不丢）─────────────
# brick_compose.yaml 把宿主目录（默认 /nvm）挂进 companion 容器，
# 历史记录写在这里，App Lab 重新导入项目时该宿主目录保留，历史不丢。

NVM_DIR = os.environ.get("NVM_DIR", "/nvm")
NVM_HISTORY_PATH = os.path.join(NVM_DIR, "history.json")
_nvm_lock = threading.Lock()
_nvm_records: List[Dict] = []
NVM_MAX = 20000  # 内存/文件最多保留条数，超出丢弃最旧


def _load_nvm():
    global _nvm_records
    try:
        if os.path.exists(NVM_HISTORY_PATH):
            with open(NVM_HISTORY_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                _nvm_records = data
                print(f"[nvm] 已从 {NVM_HISTORY_PATH} 载入 {len(_nvm_records)} 条历史")
    except Exception as exc:
        print(f"[nvm] 载入失败: {exc}")


def _save_nvm():
    try:
        os.makedirs(NVM_DIR, exist_ok=True)
        with _nvm_lock:
            with open(NVM_HISTORY_PATH, "w", encoding="utf-8") as f:
                json.dump(_nvm_records, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        print(f"[nvm] 保存失败: {exc}")


def nvm_append(record: Dict) -> int:
    global _nvm_records
    with _nvm_lock:
        _nvm_records.append(record)
        if len(_nvm_records) > NVM_MAX:
            _nvm_records = _nvm_records[-NVM_MAX:]
        count = len(_nvm_records)
    # 异步落盘，避免阻塞请求
    threading.Thread(target=_save_nvm, daemon=True).start()
    return count


def nvm_load() -> List[Dict]:
    with _nvm_lock:
        return list(_nvm_records)


# ── 蓝牙连接 + GATT 枚举（点设备「尝试连接」用）──────────────────────

def _find_device_path(mac: str):
    """按 MAC 在 BlueZ 托管对象里找到设备 D-Bus 路径。"""
    mac = (mac or "").upper()
    if not mac:
        return None
    try:
        objs = _get_managed_objects()
    except Exception as exc:
        print(f"[proxy/ble] GetManagedObjects 失败: {exc}")
        return None
    for path, ifaces in objs.items():
        if "org.bluez.Device1" in ifaces:
            props = _unwrap(ifaces["org.bluez.Device1"])
            if (props.get("Address") or "").upper() == mac:
                return path
    return None


def ble_connect(mac: str, timeout: float = 15.0) -> Dict:
    """连接设备并枚举其 GATT 服务/特征（profiles）。

    返回 {ok, mac, connected, services:[{uuid,name,primary,characteristics:
            [{uuid,name,flags}]}], error}
    """
    dev_path = _find_device_path(mac)
    if not dev_path:
        return {"ok": False, "connected": False, "mac": mac,
                "error": "未在 BlueZ 中找到该设备，请先点一次「蓝牙扫描」使其被发现"}
    try:
        _call(dev_path, "org.bluez.Device1", BLUEZ, "Connect")
    except Exception as exc:
        return {"ok": False, "connected": False, "mac": mac,
                "error": "Connect 失败: %s" % exc}

    # 等待 GATT 服务出现（连接后 BlueZ 才开始枚举）
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            objs = _get_managed_objects()
        except Exception:
            objs = {}
        svc_paths = [p for p, ifs in objs.items()
                     if p.startswith(dev_path + "/") and "org.bluez.GattService1" in ifs]
        if svc_paths:
            break
        time.sleep(0.5)

    services = []
    try:
        objs = _get_managed_objects()
    except Exception:
        objs = {}
    for sp, ifs in objs.items():
        if not sp.startswith(dev_path + "/") or "org.bluez.GattService1" not in ifs:
            continue
        sprops = _unwrap(ifs["org.bluez.GattService1"])
        svc_uuid = sprops.get("UUID", "")
        chars = []
        for cp, cifs in objs.items():
            if not cp.startswith(sp + "/") or "org.bluez.GattCharacteristic1" not in cifs:
                continue
            cprops = _unwrap(cifs["org.bluez.GattCharacteristic1"])
            chars.append({
                "uuid": cprops.get("UUID", ""),
                "name": _uuid_to_name(cprops.get("UUID", "")),
                "flags": cprops.get("Flags", []) or [],
            })
        services.append({
            "uuid": svc_uuid,
            "name": _uuid_to_name(svc_uuid),
            "primary": bool(sprops.get("Primary", True)),
            "characteristics": chars,
        })
    # 按「主服务优先 + UUID」排序，便于阅读
    services.sort(key=lambda s: (not s["primary"], s["uuid"]))
    return {"ok": True, "connected": True, "mac": mac, "services": services}


def ble_disconnect(mac: str) -> Dict:
    dev_path = _find_device_path(mac)
    if not dev_path:
        return {"ok": False, "mac": mac, "error": "未在 BlueZ 中找到该设备"}
    try:
        _call(dev_path, "org.bluez.Device1", BLUEZ, "Disconnect")
        return {"ok": True, "connected": False, "mac": mac}
    except Exception as exc:
        return {"ok": False, "mac": mac, "error": "Disconnect 失败: %s" % exc}


# ── HTTP 服务 ──────────────────────────────────────────────────────────

class _Handler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, obj: Dict) -> None:
        payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in ("/health", "/health/"):
            self._send_json(200, {"ok": True, "service": "wifi-bt-proxy"})
        elif path.startswith("/scan/wifi"):
            ok = JEEPNEY_OK
            aps = scan_wifi() if ok else []
            self._send_json(200, {
                "ok": ok,
                "aps": aps,
                "error": ("" if ok else f"jeepney 不可用：{JEEPNEY_ERROR}"),
            })
        elif path.startswith("/scan/bt"):
            ok = JEEPNEY_OK
            devs = scan_ble() if ok else []
            self._send_json(200, {
                "ok": ok,
                "devices": devs,
                "error": ("" if ok else f"jeepney 不可用：{JEEPNEY_ERROR}"),
            })
        elif path.startswith("/ble/connect") or path.startswith("/ble/disconnect"):
            q = parse_qs(urlparse(self.path).query)
            mac = (q.get("mac") or [""])[0]
            if not mac:
                self._send_json(400, {"ok": False, "error": "缺少 mac 参数"})
            elif path.startswith("/ble/connect"):
                self._send_json(200, ble_connect(mac))
            else:
                self._send_json(200, ble_disconnect(mac))
        elif path == "/history/load":
            self._send_json(200, {"records": nvm_load(), "count": len(_nvm_records)})
        else:
            self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/history/append":
            try:
                length = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(length) if length else b"{}"
                rec = json.loads(raw.decode("utf-8", "replace"))
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": "请求体解析失败: %s" % exc})
                return
            if not isinstance(rec, dict):
                self._send_json(400, {"ok": False, "error": "记录必须是 JSON 对象"})
                return
            count = nvm_append(rec)
            self._send_json(200, {"ok": True, "count": count})
        else:
            self._send_json(404, {"ok": False, "error": "not found"})

    # 安静日志，避免刷屏
    def log_message(self, *args) -> None:  # noqa: ANN001, ANN002
        pass


def main() -> None:
    port = int(os.environ.get("PROXY_PORT", "9876"))
    _load_nvm()
    server = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
    print(f"[wifi_bt_proxy] 监听 0.0.0.0:{port}  jeepney={'OK' if JEEPNEY_OK else '缺失'}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
