import 'dart:async';
import 'dart:typed_data';
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import '../services/api_service.dart';
import '../services/firebase_service.dart';
import '../services/presensi_service.dart';

class RegistrasiWajahScreen extends StatefulWidget {
  const RegistrasiWajahScreen({super.key});

  @override
  State<RegistrasiWajahScreen> createState() => _RegistrasiWajahScreenState();
}

class _RegistrasiWajahScreenState extends State<RegistrasiWajahScreen> {
  final _nimController = TextEditingController();
  final _namaController = TextEditingController();
  bool _isCapturing = false;
  int _samplesCaptured = 0;
  String? _statusMessage;
  Uint8List? _liveFrameBytes;
  Timer? _frameTimer;
  bool _fetchingFrame = false;

  @override
  void initState() {
    super.initState();
    _fetchLiveFrame();
    _frameTimer = Timer.periodic(
      const Duration(milliseconds: 120),
      (_) => _fetchLiveFrame(),
    );
  }

  @override
  void dispose() {
    _frameTimer?.cancel();
    _nimController.dispose();
    _namaController.dispose();
    super.dispose();
  }

  Future<void> _fetchLiveFrame() async {
    if (_fetchingFrame || !mounted) return;
    _fetchingFrame = true;
    try {
      final res = await http
          .get(
            Uri.parse(ApiService().getCameraFrameUrl()),
            headers: ApiService().authHeaders,
          )
          .timeout(const Duration(seconds: 2));
      if (mounted && res.statusCode == 200 && res.bodyBytes.isNotEmpty) {
        setState(() => _liveFrameBytes = res.bodyBytes);
      }
    } catch (_) {
    } finally {
      _fetchingFrame = false;
    }
  }

  void _startFaceCapture() async {
    final nim = _nimController.text.trim();
    final nama = _namaController.text.trim();

    if (nim.isEmpty || nama.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text(
            'Harap lengkapi NIM dan Nama Mahasiswa terlebih dahulu!',
          ),
          backgroundColor: Colors.red,
        ),
      );
      return;
    }

    setState(() {
      _isCapturing = true;
      _samplesCaptured = 0;
      _statusMessage = 'Mengambil 15 sampel wajah asli dari live camera...';
    });

    int berhasil = 0;
    int percobaan = 0;
    String? pesanGagalTerakhir;
    const targetSampel = 15;
    const maksPercobaan = 45;

    // Ambil sampel hanya bila wajah benar-benar terdeteksi oleh backend
    while (berhasil < targetSampel && percobaan < maksPercobaan) {
      percobaan++;
      final res = await ApiService().captureRegistrasiSampel(
        nim: nim,
        nama: nama,
        index: berhasil + 1,
      );
      if (!mounted) return;
      final status = (res['status'] ?? '').toString();
      if (status == 'success') {
        berhasil++;
        pesanGagalTerakhir = null;
      } else {
        pesanGagalTerakhir = (res['pesan'] ?? 'Gagal mengambil sampel.').toString();
        // Kesalahan fatal: hentikan, tidak perlu mengulang
        if (status == 'unreachable' || status == 'invalid_nim' || status == 'error') {
          break;
        }
      }
      setState(() {
        _samplesCaptured = berhasil;
        _statusMessage = pesanGagalTerakhir == null
            ? 'Sampel wajah $berhasil dari $targetSampel tersimpan...'
            : 'Sampel $berhasil/$targetSampel — $pesanGagalTerakhir';
      });
      await Future.delayed(const Duration(milliseconds: 250));
    }

    if (!mounted) return;

    if (berhasil < 5) {
      setState(() {
        _isCapturing = false;
        _statusMessage =
            '❌ Registrasi belum disimpan. Hanya $berhasil sampel wajah valid (minimal 5).\n${pesanGagalTerakhir ?? ''}';
      });
      return;
    }

    setState(() => _statusMessage = 'Membangun database wajah AI untuk $nama...');
    final fin = await ApiService().captureRegistrasiSampel(
      nim: nim,
      nama: nama,
      index: 1,
      finalize: true,
    );
    if (!mounted) return;

    final finOk = (fin['status'] ?? '') == 'success';

    // [FIREBASE] simpan data registrasi + masukkan ke roster presensi hari ini
    final tersimpan = await FirebaseService().registrasiMahasiswa(
      nim: nim,
      nama: nama,
      jumlahSampel: berhasil,
    );
    await PresensiService().registerNewStudent(nim: nim, nama: nama);
    if (!mounted) return;

    final pesan = StringBuffer(
      finOk
          ? '✅ $nama ($nim) terdaftar: $berhasil sampel wajah dari kamera & database AI diperbarui.'
          : '⚠️ ${fin['pesan'] ?? 'Database wajah belum diperbarui.'}',
    );
    if (!tersimpan) {
      pesan.write(
          '\n⚠️ Firebase belum menyimpan data (pastikan login dengan email dosen & NIM hanya huruf/angka).');
    }

    setState(() {
      _isCapturing = false;
      _statusMessage = pesan.toString();
    });

    if (!finOk && !tersimpan) return;

    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(finOk ? 'Registrasi Berhasil' : 'Registrasi Sebagian Berhasil'),
        content: Text(pesan.toString()),
        actions: [
          ElevatedButton(
            onPressed: () {
              Navigator.pop(ctx);
              Navigator.pop(context);
            },
            child: const Text('Selesai'),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFFF4F6F9),
      appBar: AppBar(
        title: const Text(
          'Registrasi Mahasiswa Baru',
          style: TextStyle(
            color: Color(0xFF1E293B),
            fontSize: 17,
            fontWeight: FontWeight.bold,
          ),
        ),
        backgroundColor: Colors.white,
        elevation: 0.5,
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.all(20.0),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            // Preview Frame CCTV
            Container(
              height: 220,
              decoration: BoxDecoration(
                color: Colors.black,
                borderRadius: BorderRadius.circular(16),
                boxShadow: [
                  BoxShadow(
                    color: Colors.black.withValues(alpha: 0.1),
                    blurRadius: 10,
                    offset: const Offset(0, 4),
                  ),
                ],
              ),
              clipBehavior: Clip.antiAlias,
              child: Stack(
                alignment: Alignment.center,
                children: [
                  if (_liveFrameBytes != null)
                    Positioned.fill(
                      child: Image.memory(
                        _liveFrameBytes!,
                        fit: BoxFit.cover,
                        gaplessPlayback: true,
                      ),
                    )
                  else
                    Container(
                      color: const Color(0xFF0F172A),
                      child: Center(
                        child: Column(
                          mainAxisAlignment: MainAxisAlignment.center,
                          children: [
                            Icon(
                              Icons.camera_alt_outlined,
                              size: 44,
                              color: Colors.white.withValues(alpha: 0.4),
                            ),
                            const SizedBox(height: 6),
                            Text(
                              'Menghubungkan Live Camera (${ApiService().baseUrl})...',
                              style: TextStyle(
                                color: Colors.white.withValues(alpha: 0.6),
                                fontSize: 12,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  // Reticle / Face Target Box
                  Container(
                    width: 130,
                    height: 150,
                    decoration: BoxDecoration(
                      border: Border.all(
                        color: _isCapturing
                            ? Colors.greenAccent
                            : Colors.white70,
                        width: 2,
                      ),
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: Column(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        Padding(
                          padding: const EdgeInsets.all(4.0),
                          child: Text(
                            _isCapturing
                                ? '$_samplesCaptured / 15'
                                : 'Posisikan Wajah',
                            style: TextStyle(
                              color: _isCapturing
                                  ? Colors.greenAccent
                                  : Colors.white70,
                              fontSize: 10,
                              fontWeight: FontWeight.bold,
                            ),
                          ),
                        ),
                        if (_isCapturing)
                          const Padding(
                            padding: EdgeInsets.only(bottom: 8.0),
                            child: SizedBox(
                              height: 16,
                              width: 16,
                              child: CircularProgressIndicator(
                                strokeWidth: 2,
                                color: Colors.greenAccent,
                              ),
                            ),
                          ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 24),

            // Form Input Mahasiswa
            Container(
              padding: const EdgeInsets.all(18),
              decoration: BoxDecoration(
                color: Colors.white,
                borderRadius: BorderRadius.circular(16),
                boxShadow: [
                  BoxShadow(
                    color: Colors.black.withValues(alpha: 0.04),
                    blurRadius: 8,
                    offset: const Offset(0, 4),
                  ),
                ],
              ),
              child: Column(
                children: [
                  TextField(
                    controller: _nimController,
                    decoration: const InputDecoration(
                      labelText: 'Nomor Induk Mahasiswa (NIM)',
                      hintText: 'Contoh: E41249999',
                      prefixIcon: Icon(Icons.badge_outlined),
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 14),
                  TextField(
                    controller: _namaController,
                    decoration: const InputDecoration(
                      labelText: 'Nama Lengkap Mahasiswa',
                      hintText: 'Contoh: Budi Santoso',
                      prefixIcon: Icon(Icons.person_outline),
                      border: OutlineInputBorder(),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 18),

            if (_statusMessage != null)
              Container(
                padding: const EdgeInsets.all(12),
                margin: const EdgeInsets.only(bottom: 16),
                decoration: BoxDecoration(
                  color: const Color(0xFFEFF6FF),
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: Colors.blue.shade200),
                ),
                child: Text(
                  _statusMessage!,
                  style: const TextStyle(
                    fontSize: 12,
                    color: Color(0xFF1E3A8A),
                  ),
                ),
              ),

            // Capture Button
            ElevatedButton.icon(
              onPressed: _isCapturing ? null : _startFaceCapture,
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF1E3A8A),
                foregroundColor: Colors.white,
                padding: const EdgeInsets.symmetric(vertical: 16),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(12),
                ),
              ),
              icon: _isCapturing
                  ? const SizedBox(
                      height: 18,
                      width: 18,
                      child: CircularProgressIndicator(
                        strokeWidth: 2,
                        color: Colors.white,
                      ),
                    )
                  : const Icon(Icons.camera_alt_rounded),
              label: Text(
                _isCapturing
                    ? 'Sedang Mengambil Sampel...'
                    : 'Ambil 15 Sampel Wajah dari CCTV',
                style: const TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}