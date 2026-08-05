# -*- coding: utf-8 -*-
"""
运动状态识别（基于 IMU 三轴加速度）
===================================
把三轴加速度 (ax,ay,az) 识别为四种三维状态之一：
  - 静止  ：动态加速度幅值方差很小，且朝向接近重力方向
  - 运动中：动态加速度幅值方差超过阈值（物体在运输/搬运中）
  - 震动  ：某帧动态加速度突增超过冲击阈值（跌落/磕碰/剧烈颠簸）
  - 倾斜  ：静置时朝向相对重力方向偏离超过阈值（包装倾倒）

算法轻量，适合在 MPU(Python) 侧实时跑；阈值来自 config.json 的 motion 段。

代码注释用简体中文，标识符保留英文。
"""

import math


class MotionDetector:
    def __init__(self, cfg=None, window=25):
        cfg = cfg or {}
        self.moving_var = float(cfg.get("moving_var_threshold", 0.02))
        self.shock_g = float(cfg.get("shock_threshold_g", 1.5))
        self.tilt_deg = float(cfg.get("tilt_threshold_deg", 35))
        self.window = window
        self.dyn = []  # 动态加速度幅值历史窗口

    @staticmethod
    def _dyn_mag(imu):
        ax = imu.get("ax", 0.0)
        ay = imu.get("ay", 0.0)
        az = imu.get("az", 1.0)
        mag = math.sqrt(ax * ax + ay * ay + az * az)
        return mag - 1.0  # 减去重力约 1g

    def update(self, imu):
        ax = imu.get("ax", 0.0)
        ay = imu.get("ay", 0.0)
        az = imu.get("az", 1.0)
        mag = math.sqrt(ax * ax + ay * ay + az * az)
        d = mag - 1.0
        self.dyn.append(d)
        if len(self.dyn) > self.window:
            self.dyn.pop(0)

        # 动态加速度幅值方差
        if len(self.dyn) >= 3:
            mean = sum(self.dyn) / len(self.dyn)
            var = sum((x - mean) ** 2 for x in self.dyn) / len(self.dyn)
        else:
            var = 0.0

        # 倾斜角：加速度向量与重力方向(0,0,1)的夹角
        norm = mag if mag > 0 else 1.0
        dot = max(-1.0, min(1.0, az / norm))
        tilt = math.degrees(math.acos(dot))

        # 状态判定（优先级：震动 > 倾斜 > 运动 > 静止）
        shock = abs(d) > self.shock_g
        moving = var > self.moving_var
        tilt_exceed = tilt > self.tilt_deg

        if shock:
            state = "震动"
        elif tilt_exceed and not moving:
            state = "倾斜"
        elif moving:
            state = "运动中"
        else:
            state = "静止"

        confidence = round(min(1.0, math.sqrt(var) / 0.3 + 0.3), 2)

        return {
            "state": state,
            "confidence": confidence,
            "ax": round(ax, 3),
            "ay": round(ay, 3),
            "az": round(az, 3),
            "accel_mag": round(mag, 3),
            "dyn_mag": round(d, 3),
            "variance": round(var, 4),
            "tilt_deg": round(tilt, 1),
        }
