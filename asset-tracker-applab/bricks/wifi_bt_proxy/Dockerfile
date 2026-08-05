# ════════════════════════════════════════════════════════════════════════
# wifi_bt_proxy companion 镜像构建文件
#
# 关键改动（v4.1.1）：companion 不再用 `image: python:3.13-slim` 显式从
# Docker Hub 拉取（板子连不上 registry-1.docker.io 时会超时导致整个 App
# 预置失败）。改为本地 `build:`，复用板子上**已缓存**的 python:3.13-slim
# 基础层——docker compose build 用本地缓存、不会去 Docker Hub 校验 digest，
# 因此完全不依赖外网。jeepney 在构建阶段装好，运行时无需联网 pip install。
#
# 构建上下文 = 本目录（bricks/wifi_bt_proxy/），proxy_server.py 已在此。
# ════════════════════════════════════════════════════════════════════════
FROM python:3.13-slim

# 以 root 运行，确保能连接宿主 system bus socket（通常 root:messagebus 0660）
USER 0:0

WORKDIR /app

# 预装 jeepney（纯 Python D-Bus 客户端），避免运行时联网 pip install
RUN pip install --no-cache-dir jeepney

# 把代理脚本拷进镜像（运行时也可被 compose 的 volume 挂载覆盖，便于不重建改代码）
COPY proxy_server.py /app/proxy_server.py

EXPOSE 9876

CMD ["python", "/app/proxy_server.py"]
