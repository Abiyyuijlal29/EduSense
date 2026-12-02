import 'dart:async';
import 'dart:convert';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import '../models/user_dosen.dart';
import '../models/mahasiswa.dart';
import '../models/iot_state.dart';
import 'firebase_service.dart';
import 'auth_service.dart';
import 'presensi_service.dart';

class ApiService {
  static final ApiService _instance = ApiService._internal();
  factory ApiService() => _instance;
  ApiService._internal();

  // URL default: localhost untuk Flutter Web / Laptop, dan IP Wi-Fi laptop untuk HP di jaringan yang sama
  String baseUrl = kIsWeb
      ? 'http://127.0.0.1:8000'
      : 'http://10.10.180.237:8000';

  UserDosen? currentUser;
  String? authToken; // Menyimpan JWT Access Token setelah login
  AuthService get auth => AuthService();
  PresensiService get presensiService => PresensiService();

  /// Header HTTP standar yang otomatis menyertakan Bearer Token jika sudah login
  Map<String, String> get authHeaders => {
        'Content-Type': 'application/json',
        if (authToken != null && authToken!.isNotEmpty)
          'Authorization': 'Bearer $authToken',
      };

  void updateBaseUrl(String newUrl) {
    String cleanUrl = newUrl.trim();
    if (cleanUrl.endsWith('/')) {
      cleanUrl = cleanUrl.substring(0, cleanUrl.length - 1);
    }
    baseUrl = cleanUrl;
  }

  // 1. Cek Koneksi Server
  Future<bool> checkServerHealth() async {
    try {
      final response = await http
          .get(Uri.parse('$baseUrl/'))
          .timeout(const Duration(seconds: 4));
      return response.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  // 2. Login Dosen
  // Urutan: (1) Firebase Authentication + profil dari node "dosen" di Firebase,
  //         (2) cadangan: server FastAPI (termasuk login memakai NIP).
  Future<UserDosen> login(String username, String password) async {
    final input = username.trim();

    // [FIREBASE] sumber utama: login memakai email yang diketik
    if (input.contains('@')) {
      final berhasil = await FirebaseService().signIn(input, password);
      if (!berhasil) {
        throw Exception('Email atau kata sandi Firebase salah.');
      }

      var profil = await FirebaseService().getDosen(input);
      if (profil == null) {
        // Fallback: Jika email terdaftar di Firebase Auth tapi belum tersinkron di node 'dosen',
        // buat profil default otomatis agar dosen tetap bisa masuk ke dashboard
        final emailPrefix = input.split('@').first;
        final formattedName = emailPrefix
            .replaceAll(RegExp(r'[._-]'), ' ')
            .split(' ')
            .map((s) => s.isNotEmpty ? s[0].toUpperCase() + s.substring(1) : '')
            .join(' ');
        
        final fallbackProfil = UserDosen(
          nip: emailPrefix,
          nama: formattedName.isNotEmpty ? formattedName : 'Dosen EduSense',
          email: input,
          programStudi: 'Teknik Informatika',
          mataKuliah: 'Vision AI & IoT Smart Classroom',
          kelasAktif: 'TI-3A',
        );

        try {
          await FirebaseService().registerDosenAccount(
            nama: fallbackProfil.nama,
            nip: fallbackProfil.nip,
            email: fallbackProfil.email,
            password: password,
          );
        } catch (_) {}

        profil = fallbackProfil;
      }

      currentUser = profil;
      // Ambil juga JWT token dari server FastAPI jika online
      try {
        final apiRes = await http.post(
          Uri.parse('$baseUrl/api/auth/login'),
          headers: {'Content-Type': 'application/json'},
          body: jsonEncode({'username_atau_email': input, 'password': password}),
        ).timeout(const Duration(seconds: 4));
        if (apiRes.statusCode == 200) {
          final d = jsonDecode(apiRes.body);
          authToken = d['access_token'];
        }
      } catch (_) {}
      return profil;
    }

    // Cadangan: server FastAPI
    http.Response? response;
    try {
      response = await http
          .post(
            Uri.parse('$baseUrl/api/auth/login'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({
              'username_atau_email': input,
              'password': password,
            }),
          )
          .timeout(const Duration(seconds: 5));
    } catch (_) {
      response = null;
    }

    if (response == null) {
      throw Exception(
          'Login gagal. Periksa email/kata sandi, atau server tidak dapat dihubungi.');
    }

    if (response.statusCode == 200) {
      final data = jsonDecode(response.body);
      // [SECURITY] Simpan JWT Access Token untuk request selanjutnya
      authToken = data['access_token'];
      currentUser = UserDosen.fromJson(data['data_dosen']);
      // [FIREBASE] login juga ke Firebase agar data bisa dibaca
      await FirebaseService().signIn(currentUser!.email, password);
      return currentUser!;
    }

    String pesan = 'NIP/Password salah';
    try {
      final data = jsonDecode(response.body);
      pesan = (data['detail'] ?? pesan).toString();
    } catch (_) {}
    throw Exception(pesan);
  }

  // 3. Mengambil Data Presensi Mahasiswa
  Future<List<MahasiswaPresensi>> getPresensi() async {
    // [FIREBASE] sumber utama: baca langsung dari Firebase
    final fb = await FirebaseService().getPresensi();
    if (fb != null && fb.isNotEmpty) return fb;

    // Cadangan: server FastAPI
    try {
      final response = await http
          .get(
            Uri.parse('$baseUrl/api/presensi'),
            headers: authHeaders,
          )
          .timeout(const Duration(seconds: 4));

      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        final list = (data['daftar_mahasiswa'] as List)
            .map((item) => MahasiswaPresensi.fromJson(item))
            .toList();
        return list;
      }
    } catch (_) {}

    // Tidak ada data di Firebase maupun server
    return [];
  }

  // 4. Membaca Status IoT (Suhu & Kipas)
  Future<IoTState> getIoTStatus() async {
    // [FIREBASE] sumber utama: baca langsung dari Firebase
    final fb = await FirebaseService().getIoTStatus();
    if (fb != null) return fb;

    // Cadangan: server FastAPI
    try {
      final response = await http
          .get(
            Uri.parse('$baseUrl/api/iot/status'),
            headers: authHeaders,
          )
          .timeout(const Duration(seconds: 4));

      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        return IoTState.fromJson(data['iot']);
      }
    } catch (_) {}

    // Tidak ada data: nilai bawaan model
    return IoTState.fromJson({});
  }

  // 5. Mengirim Perintah Kontrol Kipas ke IoT (Firebase RTDB + FastAPI Backend)
  Future<IoTState> updateKipas(String mode, int kecepatan) async {
    // 1. Tulis ke Firebase Realtime Database (Langsung ke ESP32)
    IoTState? fbState;
    try {
      fbState =
          await FirebaseService().updateKipas(mode, kecepatan, currentUser?.nip);
    } catch (_) {}

    // 2. Tulis juga ke server FastAPI backend agar sinkron
    IoTState? apiState;
    try {
      final response = await http
          .post(
            Uri.parse('$baseUrl/api/iot/kontrol-kipas'),
            headers: authHeaders,
            body: jsonEncode({
              'mode_kipas': mode,
              'kecepatan_kipas': kecepatan,
            }),
          )
          .timeout(const Duration(seconds: 4));

      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        apiState = IoTState.fromJson(data['iot']);
      }
    } catch (_) {}

    if (apiState != null) return apiState;
    if (fbState != null) return fbState;
    throw StateError(
      'Perintah kipas gagal dikirim ke Firebase dan server. '
      'Periksa koneksi aplikasi dan server.',
    );
  }

  // 6. Jalankan Deteksi Tidur Langsung (Inference)
  Future<Map<String, dynamic>> deteksiTidur(String pathGambar) async {
    // Inferensi gambar hanya bisa dilakukan server FastAPI
    try {
      final response = await http
          .post(
            Uri.parse('$baseUrl/api/deteksi-tidur'),
            headers: authHeaders,
            body: jsonEncode({'path_gambar': pathGambar}),
          )
          .timeout(const Duration(seconds: 8));

      if (response.statusCode == 200) {
        return jsonDecode(response.body);
      }
    } catch (_) {}

    // [FIREBASE] jika server tidak ada, pakai ringkasan monitoring terbaru dari Firebase
    final fb = await FirebaseService().getMonitoringRingkasan();
    if (fb != null) return fb;

    return {
      'status': 'kosong',
      'ringkasan': {
        'total_terdeteksi': 0,
        'siswa_memperhatikan': 0,
        'siswa_tertidur': 0
      }
    };
  }

  // 7. Kontrol Kamera Laptop / CCTV Real-time
  Future<Map<String, dynamic>> getCameraStatus() async {
    try {
      final res = await http
          .get(
            Uri.parse('$baseUrl/api/kamera/status'),
            headers: authHeaders,
          )
          .timeout(const Duration(seconds: 3));
      if (res.statusCode == 200) {
        return jsonDecode(res.body);
      }
    } catch (_) {}
    return {'is_running': false, 'fps': 0.0};
  }

  Future<Map<String, dynamic>> startCamera({
    int? cameraIndex,
    String? cameraSource,
  }) async {
    try {
      final params = <String>['force_restart=true'];
      if (cameraSource != null && cameraSource.trim().isNotEmpty) {
        params.add(
          'camera_source=${Uri.encodeQueryComponent(cameraSource.trim())}',
        );
      } else if (cameraIndex != null) {
        params.add('camera_index=$cameraIndex');
      }
      final query = '?${params.join('&')}';
      final res = await http
          .post(
            Uri.parse('$baseUrl/api/kamera/start$query'),
            headers: authHeaders,
          )
          .timeout(const Duration(seconds: 18));
      if (res.statusCode == 200) {
        return jsonDecode(res.body) as Map<String, dynamic>;
      }
      return {
        'status': 'error',
        'camera_connected': false,
        'pesan': 'Server kamera merespons HTTP ${res.statusCode}',
      };
    } on TimeoutException {
      return {
        'status': 'error',
        'camera_connected': false,
        'pesan':
            'Kamera terlalu lama merespons. Coba indeks lain atau kembali ke Webcam Laptop (Index 0).',
      };
    } catch (_) {}
    return {
      'status': 'error',
      'camera_connected': false,
      'pesan': 'Gagal menghubungi server kamera',
    };
  }

  Future<bool> stopCamera() async {
    try {
      final res = await http
          .post(
            Uri.parse('$baseUrl/api/kamera/stop'),
            headers: authHeaders,
          )
          .timeout(const Duration(seconds: 4));
      return res.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  // 8. Presensi Real-Time Berbasis Pengenalan Wajah Asli (Backend GPU CUDA)
  Future<Map<String, dynamic>?> getPresensiBackendRaw() async {
    try {
      final res = await http
          .get(
            Uri.parse('$baseUrl/api/presensi'),
            headers: authHeaders,
          )
          .timeout(const Duration(seconds: 3));
      if (res.statusCode == 200) {
        return jsonDecode(res.body) as Map<String, dynamic>;
      }
    } catch (_) {}
    return null;
  }

  Future<Map<String, dynamic>> scanPresensiKamera({bool forceOverride = false}) async {
    try {
      final uri = Uri.parse(
        '$baseUrl/api/presensi/scan-kamera?force_override=$forceOverride',
      );
      final res = await http
          .post(uri, headers: authHeaders)
          .timeout(const Duration(seconds: 8));
      final body = jsonDecode(res.body) as Map<String, dynamic>;
      if (res.statusCode == 200) {
        return body;
      }
      return {
        'status': 'error',
        'pesan': body['detail']?.toString() ?? 'Gagal memindai wajah dari kamera.',
      };
    } catch (e) {
      return {
        'status': 'error',
        'pesan': 'Server kamera AI tidak terjangkau ($baseUrl). Pastikan backend FastAPI berjalan.',
      };
    }
  }

  Future<bool> resetPresensiBackend() async {
    try {
      final res = await http
          .post(
            Uri.parse('$baseUrl/api/presensi/reset'),
            headers: authHeaders,
          )
          .timeout(const Duration(seconds: 4));
      return res.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  /// Mengunggah file dokumen bukti Sakit / Izin nyata (JPG, PNG, PDF maks 5 MB) ke backend FastAPI.
  Future<Map<String, dynamic>> uploadPresensiEvidence({
    required String nim,
    required String status,
    required List<int> fileBytes,
    required String fileName,
    String note = '',
    String dosenName = 'Dosen Pengampu',
  }) async {
    try {
      final uri = Uri.parse('$baseUrl/api/presensi/upload-bukti');
      final request = http.MultipartRequest('POST', uri);
      if (authToken != null && authToken!.isNotEmpty) {
        request.headers['Authorization'] = 'Bearer $authToken';
      }
      request.fields['nim'] = nim;
      request.fields['status'] = status;
      request.fields['note'] = note;
      request.fields['dosen_name'] = dosenName;
      request.files.add(
        http.MultipartFile.fromBytes(
          'file',
          fileBytes,
          filename: fileName,
        ),
      );
      final streamed = await request.send().timeout(const Duration(seconds: 20));
      final bodyStr = await streamed.stream.bytesToString();
      final decoded = jsonDecode(bodyStr) as Map<String, dynamic>;
      if (streamed.statusCode == 200) {
        return decoded;
      }
      return {
        'status': 'error',
        'pesan': decoded['detail']?.toString() ??
            'Gagal mengunggah bukti (HTTP ${streamed.statusCode}).',
      };
    } catch (e) {
      return {
        'status': 'error',
        'pesan':
            'Gagal mengunggah file ke server backend ($baseUrl). Pastikan server FastAPI aktif.',
      };
    }
  }

  /// Ambil 1 sampel wajah (finalize=false) atau bangun database & daftarkan (finalize=true).
  /// Mengembalikan map berisi 'status' dan 'pesan' dari backend.
  Future<Map<String, dynamic>> captureRegistrasiSampel({
    required String nim,
    required String nama,
    required int index,
    bool finalize = false,
  }) async {
    try {
      final uri = Uri.parse('$baseUrl/api/presensi/registrasi-sampel').replace(
        queryParameters: {
          'nim': nim,
          'nama': nama,
          'index': index.toString(),
          'finalize': finalize.toString(),
        },
      );
      final res = await http
          .post(uri, headers: authHeaders)
          .timeout(Duration(seconds: finalize ? 120 : 8));
      final body = jsonDecode(res.body);
      if (res.statusCode == 200 && body is Map<String, dynamic>) {
        return body;
      }
      return {
        'status': 'error',
        'pesan': (body is Map ? body['detail'] : null)?.toString() ??
            'Server menolak permintaan (${res.statusCode}).',
      };
    } catch (_) {
      return {
        'status': 'unreachable',
        'pesan': 'Server kamera AI tidak terjangkau di $baseUrl. Pastikan backend FastAPI berjalan.',
      };
    }
  }

  String getCameraFrameUrl() {
    final ts = DateTime.now().millisecondsSinceEpoch;
    final tokenPart = (authToken != null && authToken!.isNotEmpty)
        ? '&token=$authToken'
        : '';
    return '$baseUrl/api/kamera/frame?t=$ts$tokenPart';
  }
}
