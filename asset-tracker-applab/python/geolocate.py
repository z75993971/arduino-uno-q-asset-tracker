# -*- coding: utf-8 -*-
"""
Arduino Uno Q —— 云端 WiFi 定位客户端
======================================
把扫描到的 AP 列表（BSSID + 信号强度 + 信道）发送给云端定位服务，
返回真实世界经纬度与精度。

支持四套服务（通过 config.json 的 provider 切换）：
1. amap（默认，国内推荐）—— 高德「智能硬件定位」，专为无 Android/iOS 的智能硬件设计，
   端点 https://apilocate.amap.com/position（GET）。需 Web 服务类型 Key。
   返回坐标为 GCJ-02（火星坐标系），与高德地图底图天然对齐；附带中文地址描述。
2. beacondb —— Mozilla Location Service 的开源替代品，免 API Key；
   端点 https://api.beacondb.net/v1/geolocate（兼容 Ichnaea 格式）。返回 WGS-84。注意：数据库从零积累，覆盖可能不全。
3. Mozilla Location Service —— ⚠️ 公共服务已于 2024-2025 年关闭（defunct），
   老端点 location.services.mozilla.com 已失效，不建议再用；保留字段仅为兼容。
4. Google Geolocation API —— 需 Google Cloud API Key（绑卡），覆盖最全、最稳定，返回 WGS-84。

统一接口：locate(wifi_aps, config) → {lat, lon, accuracy, source, coordsys, ...} 或 None
其中 coordsys 为 "GCJ-02"（高德）或 "WGS-84"（其余），前端据此决定是否做坐标纠偏。

仅依赖 Python 标准库（urllib / json）。

代码注释用简体中文，标识符保留英文。
"""

import json
import urllib.error
import urllib.parse
import urllib.request


def _build_payload(wifi_aps, consider_ip=False):
    """构建定位请求体。"""
    payload = {
        "wifiAccessPoints": [
            {
                "macAddress": ap["bssid"],
                "signalStrength": ap.get("signal_dbm", -100),
                "channel": ap.get("channel") or 0,
            }
            for ap in wifi_aps if ap.get("bssid")
        ]
    }
    if consider_ip:
        payload["considerIp"] = True
    return payload


def _mozilla_locate(wifi_aps, api_key, timeout=10):
    """Mozilla Location Service 定位。"""
    url = "https://location.services.mozilla.com/v1/geolocate"
    if api_key:
        url += "?key=" + api_key

    payload = _build_payload(wifi_aps, consider_ip=False)

    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:200]
        print(f"[geolocate] Mozilla HTTP {e.code}: {detail}")
        return None
    except Exception as exc:
        print(f"[geolocate] Mozilla 请求失败: {exc}")
        return None

    loc = data.get("location")
    if not loc:
        return None
    return {
        "lat": loc["lat"],
        "lon": loc["lng"],
        "accuracy": data.get("accuracy"),
        "source": "Mozilla Location Service",
        "coordsys": "WGS-84",
    }


def _google_locate(wifi_aps, api_key, timeout=10):
    """Google Geolocation API 定位。"""
    if not api_key:
        return None

    url = "https://www.googleapis.com/geolocation/v1/geolocate?key=" + api_key
    payload = _build_payload(wifi_aps, consider_ip=True)

    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(f"[geolocate] Google HTTP {e.code}（请检查 Key 和 Geolocation API 是否启用）")
        return None
    except Exception as exc:
        print(f"[geolocate] Google 请求失败: {exc}")
        return None

    loc = data.get("location")
    if not loc:
        return None
    return {
        "lat": loc["lat"],
        "lon": loc["lng"],
        "accuracy": data.get("accuracy"),
        "source": "Google Geolocation API",
        "coordsys": "WGS-84",
    }


def _beacondb_locate(wifi_aps, api_key=None, timeout=10):
    """beaconDB 定位（Mozilla Location Service 的开源替代品，免 API Key）。

    端点 https://api.beacondb.net/v1/geolocate 兼容 Ichnaea/Mozilla 的
    geolocate 请求格式。数据库从零积累，覆盖可能不全；无需 API Key。
    """
    url = "https://api.beacondb.net/v1/geolocate"
    payload = _build_payload(wifi_aps, consider_ip=True)
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "User-Agent": "arduino-uno-q-wifi-scanner",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:200]
        print(f"[geolocate] beaconDB HTTP {e.code}: {detail}")
        return None
    except Exception as exc:
        print(f"[geolocate] beaconDB 请求失败: {exc}")
        return None
    loc = data.get("location")
    if not loc:
        return None
    return {
        "lat": loc["lat"],
        "lon": loc["lng"],
        "accuracy": data.get("accuracy"),
        "source": "beaconDB",
        "coordsys": "WGS-84",
    }


def _amap_locate(wifi_aps, api_key, timeout=10):
    """高德「智能硬件定位」（专为无 Android/iOS 的智能硬件设计）。

    通过上传周边 WiFi AP 的 MAC 列表反查经纬度；国内覆盖好、返回中文地址。
    端点 https://apilocate.amap.com/position（GET）。
    已实测可用的参数组合：accesstype=1（移动网络语义，但纯凭 macs 即可定位）、
    network=WIFI、cdma=0、macs=每个 AP "mac,信号,ssid,加密标志" 以 | 分隔。
    返回坐标为 GCJ-02（火星坐标系）；需要 Web 服务类型 Key。
    """
    if not api_key:
        return None

    # 构建 macs：每个 AP 为 "mac,信号dBm,ssid,加密标志(0)"，多个用 | 分隔。
    # SSID 中的逗号/竖线会破坏格式，替换为空格。
    entries = []
    for ap in wifi_aps:
        mac = (ap.get("bssid") or "").strip()
        if not mac:
            continue
        sig = ap.get("signal_dbm", -100)
        ssid = (ap.get("ssid") or "").replace(",", " ").replace("|", " ").strip()
        entries.append("%s,%s,%s,0" % (mac, sig, ssid))
    if not entries:
        return None

    params = {
        "accesstype": "1",
        "network": "WIFI",
        "cdma": "0",
        "macs": "|".join(entries),
        "key": api_key,
        "output": "json",
    }
    url = "https://apilocate.amap.com/position?" + urllib.parse.urlencode(params)

    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "arduino-uno-q-wifi-scanner"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:200]
        print(f"[geolocate] 高德 HTTP {e.code}: {detail}")
        return None
    except Exception as exc:
        print(f"[geolocate] 高德请求失败: {exc}")
        return None

    if str(data.get("status")) != "1":
        # 常见：INVALID_PARAMS / DAILY_QUERY_OVER_LIMIT / INVALID_USER_KEY / CUQPS_HAS_EXCEEDED_THE_LIMIT
        info = data.get("info") or "UNKNOWN"
        infocode = data.get("infocode") or ""
        print(f"[geolocate] 高德定位失败: {info} ({infocode})")
        raise RuntimeError(f"高德定位失败: {info} ({infocode})")

    result = data.get("result") or {}
    loc = result.get("location") or ""
    if "," not in loc:
        return None
    lng_str, lat_str = loc.split(",", 1)
    try:
        lon = float(lng_str)
        lat = float(lat_str)
    except ValueError:
        return None

    try:
        accuracy = float(result.get("radius")) if result.get("radius") else None
    except (TypeError, ValueError):
        accuracy = None

    return {
        "lat": lat,
        "lon": lon,
        "accuracy": accuracy,
        "source": "高德智能硬件定位",
        "coordsys": "GCJ-02",
        "address": result.get("desc") or "",
        "poi": result.get("poi") or "",
        "city": result.get("city") or "",
        "province": result.get("province") or "",
    }


# ──────────────────────── 统一入口 ────────────────────────

_LOCATORS = {
    "amap": _amap_locate,
    "mozilla": _mozilla_locate,
    "google": _google_locate,
    "beacondb": _beacondb_locate,
}


def locate(wifi_aps, config, timeout=10):
    """
    根据配置选 provider 并定位。

    参数：
        wifi_aps:  scanner.scan_wifi() 返回的 AP 列表
        config:    load_config() 返回的配置字典
        timeout:   HTTP 超时秒数

    返回：
        定位成功 → {lat, lon, accuracy, source}
        定位失败 → None
    """
    cfg = config or {}
    provider_name = (cfg.get("provider") or "amap").lower()
    locator = _LOCATORS.get(provider_name, _amap_locate)

    if provider_name == "amap":
        api_key = cfg.get("amap_api_key", "")
    elif provider_name == "google":
        api_key = cfg.get("google_api_key", "")
    elif provider_name == "beacondb":
        api_key = cfg.get("beacondb_api_key", "")  # 通常留空（免 key）
    else:  # mozilla 等
        api_key = cfg.get("mozilla_api_key", "")

    # beacondb 免 key；其余 provider（含高德）必须有 key 才能定位
    if not api_key and provider_name != "beacondb":
        print("[geolocate] 未配置 API Key，跳过定位")
        return None

    return locator(wifi_aps, api_key, timeout=timeout)


if __name__ == "__main__":
    # 简单自测（高德需真实 key + 真实 AP 才能定位）
    cfg = {"provider": "amap", "amap_api_key": ""}
    result = locate([], cfg)
    print("定位结果:", result)
