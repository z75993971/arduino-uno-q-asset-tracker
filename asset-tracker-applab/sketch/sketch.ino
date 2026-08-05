/*
 * 资产追踪固件 —— Arduino UNO Q (STM32U585 / Zephyr)
 * =====================================================
 * 通过 Qwiic 接口（Wire1 / I2C4）读取：
 *   - IMU（推荐 LSM6DSOX，如 SparkFun Qwiic IMU）：三轴加速度 + 三轴角速度
 *   - 环境传感器（推荐 BME280 / BME680）：温度 / 湿度 / 气压
 * 经 Bridge RPC 暴露给 MPU(Python) 侧：
 *   get_imu()  -> {ax,ay,az,gx,gy,gz}
 *   get_env()  -> {temp,humidity,pressure}
 *   get_gps()  -> GPS 模块（Qwiic GNSS）预留，暂无返回 null
 *   get_status()-> {imu_present, env_present}
 *
 * ⚠️ 硬件现实：UNO Q 板载没有 IMU / 温湿度 / 气压计，必须外接 Qwiic 模块。
 *    若上电未检测到传感器，会自动进入「模拟模式」，保证整条上报链路先跑通，
 *    等采购到模块接上 Qwiic 口即自动切换到真实数据（无需改代码）。
 *
 * 代码注释用简体中文，标识符保留英文。
 */

#include "Arduino_RouterBridge.h"

// Qwiic 连接器走 Wire1（I2C4，3.3V）。若你的板子映射不同，改为 Wire 即可。
#define QWIIC Wire1

// ── IMU: LSM6DSOX ──
#define LSM6DSOX_ADDR  0x6A
#define LSM6DSOX_WHO   0x0F
#define LSM6DSOX_CTRL1 0x10
#define LSM6DSOX_CTRL2 0x11
#define LSM6DSOX_OUTX_L_A 0x28
#define LSM6DSOX_OUTX_L_G 0x22

// ── ENV: BME280 ──
#define BME280_ADDR    0x76   // 部分模块为 0x77
#define BME280_CHIP_ID 0xD0
#define BME280_CTRL_HUM 0xF2
#define BME280_CTRL_MEAS 0xF4
#define BME280_CONFIG  0xF5
#define BME280_PRESS_MSB 0xF7
#define BME280_TEMP_MSB 0xFA
#define BME280_HUM_MSB 0xFD

bool imu_present = false;
bool env_present = false;

// BME280 校准系数
uint16_t T1 = 0; int16_t T2 = 0, T3 = 0;
uint16_t P1 = 0; int16_t P2 = 0, P3 = 0, P4 = 0, P5 = 0, P6 = 0, P7 = 0, P8 = 0, P9 = 0;
uint8_t  H1 = 0; int16_t H2 = 0; uint8_t H3 = 0; int16_t H4 = 0, H5 = 0; int8_t H6 = 0;
int32_t  t_fine = 0;

// ── I2C 基础读写 ──
uint8_t i2cReadReg(uint8_t addr, uint8_t reg) {
  QWIIC.beginTransmission(addr);
  QWIIC.write(reg);
  if (QWIIC.endTransmission(false) != 0) return 0;
  QWIIC.requestFrom((int)addr, 1);
  return QWIIC.read();
}
void i2cWriteReg(uint8_t addr, uint8_t reg, uint8_t val) {
  QWIIC.beginTransmission(addr);
  QWIIC.write(reg);
  QWIIC.write(val);
  QWIIC.endTransmission();
}
int16_t i2cReadReg16(uint8_t addr, uint8_t reg) {
  uint8_t lo = i2cReadReg(addr, reg);
  uint8_t hi = i2cReadReg(addr, reg + 1);
  return (int16_t)((hi << 8) | lo);
}
uint16_t i2cReadU16(uint8_t addr, uint8_t reg) {
  uint8_t lo = i2cReadReg(addr, reg);
  uint8_t hi = i2cReadReg(addr, reg + 1);
  return (uint16_t)((hi << 8) | lo);
}

// ── IMU 检测与初始化 ──
void initIMU() {
  uint8_t who = i2cReadReg(LSM6DSOX_ADDR, LSM6DSOX_WHO);
  if (who == 0x6C) {
    // 12.5Hz, ±2g（accel）；12.5Hz, 250dps（gyro）
    i2cWriteReg(LSM6DSOX_ADDR, LSM6DSOX_CTRL1, 0x20);
    i2cWriteReg(LSM6DSOX_ADDR, LSM6DSOX_CTRL2, 0x20);
    imu_present = true;
    Serial.println("[sketch] IMU(LSM6DSOX) 已就绪");
  } else {
    imu_present = false;
    Serial.printf("[sketch] 未检测到 IMU (WHO=0x%02X)，进入模拟模式\n", who);
  }
}

void readIMU(float &ax, float &ay, float &az, float &gx, float &gy, float &gz) {
  if (!imu_present) {
    // 模拟：静止 + 偶尔抖动
    static uint32_t t = 0; t++;
    float moving = (t / 100) % 2 == 0 ? 1.0 : 0.0;
    ax = moving * 0.4f * sin(t * 0.1f);
    ay = moving * 0.3f * cos(t * 0.13f);
    az = 1.0f + 0.02f * sin(t * 0.07f);
    gx = gy = gz = 0.0f;
    return;
  }
  int16_t axr = i2cReadReg16(LSM6DSOX_ADDR, LSM6DSOX_OUTX_L_A);
  int16_t ayr = i2cReadReg16(LSM6DSOX_ADDR, LSM6DSOX_OUTX_L_A + 2);
  int16_t azr = i2cReadReg16(LSM6DSOX_ADDR, LSM6DSOX_OUTX_L_A + 4);
  int16_t gxr = i2cReadReg16(LSM6DSOX_ADDR, LSM6DSOX_OUTX_L_G);
  int16_t gyr = i2cReadReg16(LSM6DSOX_ADDR, LSM6DSOX_OUTX_L_G + 2);
  int16_t gzr = i2cReadReg16(LSM6DSOX_ADDR, LSM6DSOX_OUTX_L_G + 4);
  // ±2g: 0.061 mg/LSB -> 0.000061 g/LSB；250dps: 8.75 mdps/LSB -> 0.00875 dps/LSB
  ax = axr * 0.000061f; ay = ayr * 0.000061f; az = azr * 0.000061f;
  gx = gxr * 0.00875f;  gy = gyr * 0.00875f;  gz = gzr * 0.00875f;
}

// ── BME280 校准读取 ──
void readBME280Calib() {
  T1 = i2cReadU16(BME280_ADDR, 0x88);
  T2 = i2cReadReg16(BME280_ADDR, 0x8A);
  T3 = i2cReadReg16(BME280_ADDR, 0x8C);
  P1 = i2cReadU16(BME280_ADDR, 0x8E);
  P2 = i2cReadReg16(BME280_ADDR, 0x90);
  P3 = i2cReadReg16(BME280_ADDR, 0x92);
  P4 = i2cReadReg16(BME280_ADDR, 0x94);
  P5 = i2cReadReg16(BME280_ADDR, 0x96);
  P6 = i2cReadReg16(BME280_ADDR, 0x98);
  P7 = i2cReadReg16(BME280_ADDR, 0x9A);
  P8 = i2cReadReg16(BME280_ADDR, 0x9C);
  P9 = i2cReadReg16(BME280_ADDR, 0x9E);
  H1 = i2cReadReg(BME280_ADDR, 0xA1);
  H2 = i2cReadReg16(BME280_ADDR, 0xE1);
  H3 = i2cReadReg(BME280_ADDR, 0xE3);
  uint8_t e4 = i2cReadReg(BME280_ADDR, 0xE4);
  uint8_t e5 = i2cReadReg(BME280_ADDR, 0xE5);
  uint8_t e6 = i2cReadReg(BME280_ADDR, 0xE6);
  H4 = (int16_t)((e4 << 4) | (e5 & 0x0F));
  H5 = (int16_t)((e6 << 4) | (e5 >> 4));
  H6 = (int8_t)i2cReadReg(BME280_ADDR, 0xE7);
}

void initENV() {
  uint8_t id = i2cReadReg(BME280_ADDR, BME280_CHIP_ID);
  if (id == 0x60) {
    readBME280Calib();
    i2cWriteReg(BME280_ADDR, BME280_CTRL_HUM, 0x01);
    i2cWriteReg(BME280_ADDR, BME280_CTRL_MEAS, 0x27); // temp×1 press×1 normal
    env_present = true;
    Serial.println("[sketch] ENV(BME280) 已就绪");
  } else {
    env_present = false;
    Serial.printf("[sketch] 未检测到 BME280 (ID=0x%02X)，进入模拟模式\n", id);
  }
}

// BME280 补偿（标准 Bosch 公式）
float compensateTemp(int32_t adc_t) {
  float var1 = (adc_t / 16384.0f - T1 / 1024.0f) * T2;
  float var2 = (adc_t / 131072.0f - T1 / 8192.0f) * (adc_t / 131072.0f - T1 / 8192.0f) * T3;
  t_fine = (int32_t)(var1 + var2);
  return t_fine / 5120.0f;
}
float compensatePress(int32_t adc_p) {
  float var1 = t_fine / 2.0f - 64000.0f;
  float var2 = var1 * var1 * P6 / 32768.0f;
  var2 = var2 + var1 * P5 * 2.0f;
  var2 = var2 / 4.0f + P4 * 65536.0f;
  var1 = (P3 * var1 * var1 / 16384.0f + P2 * var1) / 524288.0f;
  var1 = (1.0f + var1 / 32768.0f) * P1;
  if (var1 == 0.0f) return 0;
  float p = 1048576.0f - adc_p;
  p = (p - var2 / 4096.0f) * 6250.0f / var1;
  var1 = P9 * p * p / 2147483648.0f;
  var2 = p * P8 / 32768.0f;
  return p + (var1 + var2 + P7) / 16.0f;
}
float compensateHum(int32_t adc_h) {
  float var1 = t_fine - 76800.0f;
  var1 = (adc_h - (H4 * 64.0f + H5 / 16384.0f * var1)) * (H2 / 65536.0f * (1.0f + H6 / 67108864.0f * var1 * (1.0f + H3 / 67108864.0f * var1)));
  float h = var1 * (1.0f - H1 * var1 / 524288.0f);
  return constrain(h, 0.0f, 100.0f);
}

void readENV(float &temp, float &hum, float &pres) {
  if (!env_present) {
    static uint32_t t = 0; t++;
    temp = 5.0f + 1.5f * sin(t * 0.01f);   // 冷链约 5°C
    hum  = 60.0f + 8.0f * sin(t * 0.007f);
    pres = 1013.0f + 3.0f * sin(t * 0.005f);
    return;
  }
  int32_t adc_p = ((int32_t)i2cReadReg(BME280_ADDR, BME280_PRESS_MSB) << 12) |
                  ((int32_t)i2cReadReg(BME280_ADDR, BME280_PRESS_MSB + 1) << 4) |
                  (i2cReadReg(BME280_ADDR, BME280_PRESS_MSB + 2) >> 4);
  int32_t adc_t = ((int32_t)i2cReadReg(BME280_ADDR, BME280_TEMP_MSB) << 12) |
                  ((int32_t)i2cReadReg(BME280_ADDR, BME280_TEMP_MSB + 1) << 4) |
                  (i2cReadReg(BME280_ADDR, BME280_TEMP_MSB + 2) >> 4);
  int32_t adc_h = ((int32_t)i2cReadReg(BME280_ADDR, BME280_HUM_MSB) << 8) |
                  i2cReadReg(BME280_ADDR, BME280_HUM_MSB + 1);
  temp = compensateTemp(adc_t);
  pres = compensatePress(adc_p) / 100.0f; // Pa -> hPa
  hum  = compensateHum(adc_h);
}

// ── Bridge 服务 ──
void get_imu() {
  float ax, ay, az, gx, gy, gz;
  readIMU(ax, ay, az, gx, gy, gz);
  Bridge.respond({
    {"ax", ax}, {"ay", ay}, {"az", az},
    {"gx", gx}, {"gy", gy}, {"gz", gz}
  });
}
void get_env() {
  float t, h, p;
  readENV(t, h, p);
  Bridge.respond({
    {"temp", t}, {"humidity", h}, {"pressure", p}
  });
}
void get_gps() {
  // GPS 模块（Qwiic GNSS，如 u-blox SAM-M10Q）预留接口；当前返回 null
  Bridge.respond(nullptr);
}
void get_status() {
  Bridge.respond({
    {"imu_present", imu_present},
    {"env_present", env_present}
  });
}

void setup() {
  Serial.begin(9600);
  QWIIC.begin();           // Qwiic = Wire1
  Bridge.begin();
  Bridge.provide("get_imu", get_imu);
  Bridge.provide("get_env", get_env);
  Bridge.provide("get_gps", get_gps);
  Bridge.provide("get_status", get_status);
  initIMU();
  initENV();
  Serial.println("[sketch] 资产追踪固件就绪");
}

void loop() {
  // 采集由 MPU 侧按需调用 Bridge.call("get_imu"/"get_env")，此处无需轮询
  delay(1000);
}
