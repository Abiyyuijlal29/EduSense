/*
 * ==============================================================================
 * EDUSENSE SMART CLASSROOM - ESP32 FIRMWARE IOT KIPAS OTOMATIS (MOSFET PWM)
 * ==============================================================================
 * Hardware Pinout:
 * - DHT22 Pin Data : GPIO 15 (Pin D15)
 * - MOSFET PWM Pin : GPIO 18 (Pin D18)
 * 
 * Fitur:
 * 1. Membaca sensor DHT22 (Suhu & Kelembaban) dengan proteksi pembacaan valid.
 * 2. Terhubung ke Wi-Fi & Firebase Realtime Database EduSense secara berkala.
 * 3. Kirim telemetri cadangan ke REST API FastAPI backend (opsional/otomatis).
 * 4. Mendukung kontrol Mode Auto (berdasar threshold suhu + hysteresis) 
 *    dan Mode Manual dari Aplikasi EduSense (Level 0, 1, 2, 3).
 * 5. Fitur Kickstart PWM (daya penuh sejenak saat mulai berputar dari mati).
 * 6. Kompatibel dengan ESP32 Arduino Core v2.x maupun v3.x.
 *
 * PERBAIKAN (urutan kontrol):
 * - ESP32 sekarang BACA perintah (mode_kipas & kecepatan_kipas) dari Firebase
 *   DULU (GET), baru jalankan logika Auto + atur PWM, lalu kirim telemetri.
 * - PATCH ke Firebase tidak lagi menimpa mode_kipas / kecepatan_kipas milik app
 *   saat mode Manual. Di mode Auto, ESP32 hanya menulis kecepatan_kipas (hasil
 *   hitungan Auto) supaya app bisa menampilkannya.
 * ==============================================================================
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <DHT.h>

// ==========================================
// 1. KONFIGURASI WI-FI & SERVER / FIREBASE
// ==========================================
// Ganti dengan SSID dan Password Hotspot HP / Wi-Fi Anda
const char* WIFI_SSID     = "Adeliyeah";
const char* WIFI_PASSWORD = "cengkuseng";

// URL Firebase Realtime Database EduSense
const char* FIREBASE_HOST = "https://classvision-iot-default-rtdb.asia-southeast1.firebasedatabase.app";

// Alamat IP Laptop (Jalankan server backend FastAPI, cek via 'ipconfig')
const char* FASTAPI_SERVER_IP = "192.168.1.6"; 
const int   FASTAPI_PORT      = 8000;

// ==========================================
// 2. KONFIGURASI PIN & SENSOR
// ==========================================
#define DHTPIN        15     // Pin D15 (GPIO 15) untuk data DHT22
#define DHTTYPE       DHT22  // Sensor DHT22
#define MOSFET_PIN    18     // Pin D18 (GPIO 18) untuk PWM MOSFET
#define LED_INDICATOR 2      // Onboard LED indikator status Wi-Fi (GPIO 2)

// Konfigurasi PWM ESP32
#define PWM_FREQ 25000       // 25 kHz (di atas frekuensi audio, kipas senyap tanpa bunyi "nying")
#define PWM_RES  8           // Resolusi 8-bit (0 - 255)
#define PWM_CH   0           // Channel PWM untuk ESP32 core v2.x

DHT dht(DHTPIN, DHTTYPE);

// ==========================================
// 3. AMBANG BATAS SUHU & HYSTERESIS
// ==========================================
const float SUHU_LEVEL1 = 28.0;   // >= 28.0 -> Level 1 (di bawah ini kipas MATI)
const float SUHU_LEVEL2 = 29.5;   // >= 29.5 -> Level 2
const float SUHU_LEVEL3 = 31.0;   // >= 31.0 -> Level 3
const float HYSTERESIS  = 0.5;    // Selisih agar kipas tidak flip-flop nyala-mati

// ==========================================
// 4. NILAI PWM TIAP LEVEL
// ==========================================
const int PWM_LEVEL_0 = 0;        // Mati
const int PWM_LEVEL_1 = 160;      // Rendah  (~63%)
const int PWM_LEVEL_2 = 210;      // Sedang  (~82%)
const int PWM_LEVEL_3 = 255;      // Maksimal (100%)

const int KICKSTART_MS = 500;     // Dorongan awal daya penuh saat kipas mulai berputar

// ==========================================
// 5. VARIABEL SISTEM
// ==========================================
String modeKipas = "Auto";        // "Auto" atau "Manual" (sinkron dengan Aplikasi)
int levelKipas = 0;               // Level: 0, 1, 2, atau 3
int levelSebelumnya = 0;
int dutyCyclePWM = 0;             // Nilai 0 - 255
float suhuTerakhir = 28.0;
float kelembabanTerakhir = 60.0;

// Penanda: apakah field mode_kipas sudah ada di Firebase (hasil GET terakhir)
bool modeAdaDiFirebase = false;

unsigned long waktuTelemetriTerakhir = 0;
const unsigned long INTERVAL_TELEMETRI = 2500; // Kirim data setiap 2.5 detik

// Fungsi bantu: tulis nilai PWM (support ESP32 Core v3.x dan v2.x)
void tulisPWM(int nilai) {
  #if ESP_ARDUINO_VERSION >= ESP_ARDUINO_VERSION_VAL(3, 0, 0)
    ledcWrite(MOSFET_PIN, nilai);
  #else
    ledcWrite(PWM_CH, nilai);
  #endif
}

// Fungsi konversi Level (0-3) menjadi sinyal PWM MOSFET
void aturKecepatanKipas(int level) {
  switch (level) {
    case 0:  dutyCyclePWM = PWM_LEVEL_0; break;
    case 1:  dutyCyclePWM = PWM_LEVEL_1; break;
    case 2:  dutyCyclePWM = PWM_LEVEL_2; break;
    case 3:  dutyCyclePWM = PWM_LEVEL_3; break;
    default: dutyCyclePWM = PWM_LEVEL_0; break;
  }

  // Kick-start: bila baru menyala dari mati, beri daya penuh sebentar
  // agar motor kipas pasti mulai berputar lancar
  if (levelSebelumnya == 0 && level > 0 && level < 3) {
    tulisPWM(255);
    delay(KICKSTART_MS);
  }
  levelSebelumnya = level;

  tulisPWM(dutyCyclePWM);
}

// Fungsi penentu level otomatis dengan hysteresis
int tentukanLevelOtomatis(float suhu, int levelSekarang) {
  int levelBaru = levelSekarang;

  // --- Naik level ---
  if (suhu >= SUHU_LEVEL3) {
    levelBaru = 3;
  } else if (suhu >= SUHU_LEVEL2 && levelBaru < 2) {
    levelBaru = 2;
  } else if (suhu >= SUHU_LEVEL1 && levelBaru < 1) {
    levelBaru = 1;
  }

  // --- Turun level (harus turun melewati batas - HYSTERESIS) ---
  if (levelBaru == 3 && suhu < (SUHU_LEVEL3 - HYSTERESIS)) levelBaru = 2;
  if (levelBaru == 2 && suhu < (SUHU_LEVEL2 - HYSTERESIS)) levelBaru = 1;
  if (levelBaru == 1 && suhu < (SUHU_LEVEL1 - HYSTERESIS)) levelBaru = 0;

  return levelBaru;
}

// ==========================================
// 6. KOMUNIKASI CLOUD (FIREBASE & REST API)
// ==========================================

// LANGKAH 1: Baca perintah terbaru dari Aplikasi (mode & kecepatan) via GET.
// Dipanggil SEBELUM logika Auto, PWM, dan pengiriman telemetri.
void bacaPerintahFirebase() {
  if (WiFi.status() != WL_CONNECTED) return;

  WiFiClientSecure client;
  client.setInsecure();

  HTTPClient http;
  String url = String(FIREBASE_HOST) + "/iot.json";
  http.begin(client, url);

  int httpCode = http.GET();
  if (httpCode == 200) {
    String response = http.getString();
    StaticJsonDocument<1024> resDoc;
    DeserializationError error = deserializeJson(resDoc, response);

    if (!error && resDoc.is<JsonObject>()) {
      // Mode: hanya terima "Auto" atau "Manual"
      if (resDoc.containsKey("mode_kipas")) {
        String modeBaru = resDoc["mode_kipas"].as<String>();
        if (modeBaru == "Auto" || modeBaru == "Manual") {
          modeKipas = modeBaru;
          modeAdaDiFirebase = true;
        }
      }
      // Kecepatan: hanya dipakai bila mode Manual
      if (resDoc.containsKey("kecepatan_kipas") && modeKipas == "Manual") {
        int levelBaru = resDoc["kecepatan_kipas"].as<int>();
        levelKipas = constrain(levelBaru, 0, 3);
      }
      Serial.printf("[FIREBASE] GET OK -> perintah mode=%s level=%d\n", modeKipas.c_str(), levelKipas);
    } else {
      Serial.printf("[FIREBASE] Gagal baca perintah (parse): %s\n", error.c_str());
    }
  } else if (httpCode < 0) {
    Serial.printf("[FIREBASE ERROR] GET: %s\n", http.errorToString(httpCode).c_str());
  } else {
    Serial.printf("[FIREBASE] GET HTTP Code: %d\n", httpCode);
  }
  http.end();
}

// LANGKAH 3: Kirim telemetri. TIDAK menimpa field kontrol milik app.
void sinkronisasiFirebase(float suhu, float kelembaban) {
  if (WiFi.status() != WL_CONNECTED) return;

  WiFiClientSecure client;
  client.setInsecure(); // Mengabaikan validasi SSL certificate Firebase agar HTTPS ESP32 berhasil

  HTTPClient http;
  String url = String(FIREBASE_HOST) + "/iot.json";
  http.begin(client, url);
  http.addHeader("Content-Type", "application/json");

  // Buat payload JSON telemetri untuk Aplikasi Mobile
  StaticJsonDocument<256> doc;
  doc["suhu"] = suhu;
  doc["kelembaban"] = kelembaban;
  doc["status_ruangan"] = (modeKipas == "Auto") ? "Otomatis Suhu" : "Manual Dosen";

  // Mode Auto: ESP32 yang menentukan level, jadi boleh ditulis agar app bisa menampilkan.
  // Mode Manual: level dimiliki app, jangan ditimpa.
  if (modeKipas == "Auto") {
    doc["kecepatan_kipas"] = levelKipas;
  }
  // mode_kipas hanya ditulis bila belum ada di Firebase (inisialisasi pertama)
  if (!modeAdaDiFirebase) {
    doc["mode_kipas"] = modeKipas;
    if (modeKipas == "Manual") {
      doc["kecepatan_kipas"] = levelKipas;
    }
  }

  String requestBody;
  serializeJson(doc, requestBody);

  int httpCode = http.PATCH(requestBody);
  Serial.printf("[FIREBASE] PATCH HTTP Code: %d\n", httpCode);

  if (httpCode == 200) {
    modeAdaDiFirebase = true; // field mode_kipas sudah tersimpan
  } else if (httpCode < 0) {
    Serial.printf("[FIREBASE ERROR] %s\n", http.errorToString(httpCode).c_str());
  }
  http.end();

  // Sinkronisasi ganda ke node /iot_ruangan/ruang_lab.json agar semua listener aplikasi menerima
  String urlLab = String(FIREBASE_HOST) + "/iot_ruangan/ruang_lab.json";
  http.begin(client, urlLab);
  http.addHeader("Content-Type", "application/json");

  // Node ruang_lab: kirim semua field (mode & level) apa adanya setelah perintah terbaru dibaca,
  // sehingga isinya sudah sinkron dengan perintah dari app.
  StaticJsonDocument<256> docLab;
  docLab["suhu"] = suhu;
  docLab["kelembaban"] = kelembaban;
  docLab["mode_kipas"] = modeKipas;
  docLab["kecepatan_kipas"] = levelKipas;
  docLab["status_ruangan"] = (modeKipas == "Auto") ? "Otomatis Suhu" : "Manual Dosen";
  String bodyLab;
  serializeJson(docLab, bodyLab);

  http.PATCH(bodyLab);
  http.end();
}

void sinkronisasiFastAPI(float suhu, float kelembaban) {
  if (WiFi.status() != WL_CONNECTED) return;

  HTTPClient http;
  String url = "http://" + String(FASTAPI_SERVER_IP) + ":" + String(FASTAPI_PORT) + "/api/iot/telemetri";
  http.begin(url);
  http.addHeader("Content-Type", "application/json");

  StaticJsonDocument<256> doc;
  doc["suhu"] = suhu;
  doc["kelembaban"] = kelembaban;
  doc["mode_kipas"] = modeKipas;
  doc["kecepatan_kipas"] = levelKipas;
  doc["id_perangkat"] = "ESP32_Smart_Classroom";

  String requestBody;
  serializeJson(doc, requestBody);

  int httpCode = http.POST(requestBody);
  if (httpCode == 200) {
    String response = http.getString();
    StaticJsonDocument<256> resDoc;
    if (!deserializeJson(resDoc, response)) {
      if (resDoc.containsKey("mode_kipas")) {
        modeKipas = resDoc["mode_kipas"].as<String>();
      }
      if (resDoc.containsKey("kecepatan_kipas") && modeKipas == "Manual") {
        levelKipas = resDoc["kecepatan_kipas"].as<int>();
      }
    }
  }
  http.end();
}

// ==========================================
// 7. SETUP
// ==========================================
void setup() {
  Serial.begin(115200);
  delay(1500);

  Serial.println("\n==============================================");
  Serial.println("  EduSense - Smart Fan Controller (MOSFET PWM)");
  Serial.println("  Hardware: ESP32 + DHT22 (D15) + MOSFET (D18)");
  Serial.println("==============================================");

  pinMode(LED_INDICATOR, OUTPUT);
  digitalWrite(LED_INDICATOR, LOW);

  // Inisialisasi PWM ESP32
  #if ESP_ARDUINO_VERSION >= ESP_ARDUINO_VERSION_VAL(3, 0, 0)
    ledcAttach(MOSFET_PIN, PWM_FREQ, PWM_RES);
  #else
    ledcSetup(PWM_CH, PWM_FREQ, PWM_RES);
    ledcAttachPin(MOSFET_PIN, PWM_CH);
  #endif

  tulisPWM(0);           // Pastikan kipas mati saat awal booting
  levelSebelumnya = 0;

  dht.begin();
  Serial.println("[INFO] Sensor DHT22 diinisialisasi.");

  // Koneksi Wi-Fi
  Serial.printf("[WIFI] Menghubungkan ke %s...\n", WIFI_SSID);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  int retry = 0;
  while (WiFi.status() != WL_CONNECTED && retry < 25) {
    delay(500);
    Serial.print(".");
    retry++;
  }

  if (WiFi.status() == WL_CONNECTED) {
    Serial.println("\n[WIFI] Terhubung!");
    Serial.print("[WIFI] IP ESP32: ");
    Serial.println(WiFi.localIP());
    digitalWrite(LED_INDICATOR, HIGH);
  } else {
    Serial.println("\n[WIFI] Peringatan: Wi-Fi gagal terhubung. Beroperasi offline.");
  }
}

// ==========================================
// 8. LOOP
// ==========================================
void loop() {
  unsigned long sekarang = millis();

  if (sekarang - waktuTelemetriTerakhir >= INTERVAL_TELEMETRI) {
    waktuTelemetriTerakhir = sekarang;

    float suhu = dht.readTemperature();
    float kelembaban = dht.readHumidity();

    if (isnan(suhu) || isnan(kelembaban)) {
      Serial.println("[ERROR] DHT22 tidak terbaca! Periksa kabel di Pin D15.");
    } else {
      suhuTerakhir = suhu;
      kelembabanTerakhir = kelembaban;

      // 0. BACA perintah terbaru dari Aplikasi dulu (mode & level Manual)
      bacaPerintahFirebase();

      // 1. Logika penentuan level otomatis jika mode Auto
      if (modeKipas == "Auto") {
        levelKipas = tentukanLevelOtomatis(suhuTerakhir, levelKipas);
      }

      // 2. Eksekusi ke kipas fisik via MOSFET PWM
      aturKecepatanKipas(levelKipas);

      // 3. Log Serial Monitor
      Serial.println("----------------------------------------------");
      Serial.printf("[SENSOR]  Suhu Ruang       : %.1f °C\n", suhuTerakhir);
      Serial.printf("[SENSOR]  Kelembaban       : %.1f %%\n", kelembabanTerakhir);
      Serial.printf("[KONTROL] Mode             : %s\n", modeKipas.c_str());
      Serial.printf("[STATUS]  Kecepatan Kipas  : Level %d / 3 (PWM: %d)\n",
                    levelKipas, dutyCyclePWM);
      Serial.println("----------------------------------------------");

      // 4. Sinkronisasi ke Aplikasi EduSense (Firebase & Server)
      sinkronisasiFirebase(suhuTerakhir, kelembabanTerakhir);
      // Jalur FastAPI dinonaktifkan: backend bisa menimpa perintah Manual dari app.
      // Kontrol kipas cukup lewat Firebase. Hapus tanda // di bawah kalau mau dipakai lagi.
      // sinkronisasiFastAPI(suhuTerakhir, kelembabanTerakhir);
    }
  }

  delay(50);
}