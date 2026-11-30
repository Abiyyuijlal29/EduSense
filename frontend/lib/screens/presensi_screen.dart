import 'dart:async';
import 'dart:typed_data';
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import '../models/mahasiswa.dart';
import '../services/api_service.dart';
import '../services/presensi_service.dart';
import '../widgets/student_card.dart';
import '../widgets/upload_evidence_sheet.dart';
import 'student_detail_history_screen.dart';
import 'registrasi_wajah_screen.dart';

class PresensiScreen extends StatefulWidget {
  const PresensiScreen({super.key});

  @override
  State<PresensiScreen> createState() => _PresensiScreenState();
}

class _PresensiScreenState extends State<PresensiScreen> {
  final PresensiService _presensiService = PresensiService();
  final ApiService _apiService = ApiService();
  final TextEditingController _searchController = TextEditingController();

  List<MahasiswaPresensi> _students = [];
  List<MahasiswaPresensi> _filteredStudents = [];
  bool _isLoading = true;
  StreamSubscription<List<MahasiswaPresensi>>? _subscription;

  // State Real-Time Kamera AI & Sinkronisasi Backend -> Firebase
  Timer? _backendSyncTimer;
  Timer? _liveFrameTimer;
  bool _isCameraOnline = false;
  bool _isCudaActive = false;
  bool _isSimulationMode = false;
  bool _isScanningFace = false;
  bool _showLiveCamera = true;
  double _cameraFps = 0.0;
  Map<String, dynamic>? _lastRecognized;
  Uint8List? _liveFrameBytes;
  bool _fetchingFrame = false;
  final Set<String> _promptedManualNims = {};

  @override
  void initState() {
    super.initState();
    _presensiService.init();

    // Muat data real-time dari Firebase RTDB (tanpa dummy)
    _students = _presensiService.currentStudents;
    _filteredStudents = _filterStudents(_students);
    _isLoading = _students.isEmpty;

    // Stream listener real-time tersambung langsung ke Firebase
    _subscription = _presensiService.studentsStream.listen((data) {
      if (!mounted) return;
      setState(() {
        _students = data;
        _filteredStudents = _filterStudents(data);
        _isLoading = false;
      });
    });

    _searchController.addListener(_onSearchChanged);

    // Jalankan sinkronisasi otomatis hasil deteksi wajah asli kamera AI -> Firebase
    _syncFromCameraBackend();
    _backendSyncTimer = Timer.periodic(
      const Duration(seconds: 2),
      (_) => _syncFromCameraBackend(),
    );

    // Jalankan polling frame live webcam yang mulus (~10 FPS) ketika panel kamera dibuka
    _fetchLiveCameraFrame();
    _liveFrameTimer = Timer.periodic(
      const Duration(milliseconds: 100),
      (_) {
        if (_showLiveCamera) {
          _fetchLiveCameraFrame();
        }
      },
    );
  }

  @override
  void dispose() {
    _backendSyncTimer?.cancel();
    _liveFrameTimer?.cancel();
    _subscription?.cancel();
    _searchController.dispose();
    super.dispose();
  }

  void _onSearchChanged() {
    setState(() {
      _filteredStudents = _filterStudents(_students);
    });
  }

  List<MahasiswaPresensi> _filterStudents(List<MahasiswaPresensi> source) {
    final q = _searchController.text.trim().toLowerCase();
    if (q.isEmpty) return List.from(source);
    return source.where((m) {
      return m.nama.toLowerCase().contains(q) ||
          m.nim.toLowerCase().contains(q) ||
          m.status.toLowerCase().contains(q);
    }).toList();
  }

  /// Menarik hasil pengenalan wajah asli dari Backend Kamera AI (GPU CUDA + MobileFaceNet)
  /// dan langsung menyinkronkannya ke Firebase RTDB secara real-time.
  Future<void> _syncFromCameraBackend() async {
    final res = await _apiService.getPresensiBackendRaw();
    if (!mounted) return;

    if (res == null) {
      if (_isCameraOnline) {
        setState(() => _isCameraOnline = false);
      }
      return;
    }

    final camStatus = await _apiService.getCameraStatus();
    if (!mounted) return;

    final rawList = res['daftar_mahasiswa'];
    final List<Map<String, dynamic>> backendStudents = rawList is List
        ? rawList
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList()
        : [];

    setState(() {
      _isCameraOnline = (camStatus['camera_connected'] == true) ||
          (res['camera_running'] == true);
      _isCudaActive = (res['cuda_active'] == true) ||
          (camStatus['cuda_active'] == true);
      _isSimulationMode = (camStatus['camera_connected'] == false) ||
          (res['is_simulation'] == true);
      _cameraFps = (camStatus['fps'] is num)
          ? (camStatus['fps'] as num).toDouble()
          : _cameraFps;
      _lastRecognized = res['last_recognized'] is Map
          ? Map<String, dynamic>.from(res['last_recognized'] as Map)
          : null;
    });

    if (backendStudents.isNotEmpty) {
      final pendingOverrides =
          await _presensiService.syncFromBackendCameraDetections(backendStudents);
      if (!mounted) return;

      for (final item in pendingOverrides) {
        final student = item['student'] as MahasiswaPresensi;
        final det = item['detection'] as Map<String, dynamic>;
        if (!_promptedManualNims.contains(student.nim)) {
          _promptedManualNims.add(student.nim);
          await _confirmManualOverrideFromCamera(student, det);
        }
      }
    }
  }

  /// Mengambil frame live terbaru dari kamera CCTV/Webcam backend untuk pratinjau langsung
  Future<void> _fetchLiveCameraFrame() async {
    if (_fetchingFrame || !mounted) return;
    _fetchingFrame = true;
    try {
      final res = await http
          .get(
            Uri.parse(_apiService.getCameraFrameUrl()),
            headers: _apiService.authHeaders,
          )
          .timeout(const Duration(seconds: 2));
      if (mounted && res.statusCode == 200 && res.bodyBytes.isNotEmpty) {
        setState(() {
          _liveFrameBytes = res.bodyBytes;
          _isCameraOnline = true;
        });
      }
    } catch (_) {
      // Tetap silent jika backend lokal sedang tidak menyala
    } finally {
      _fetchingFrame = false;
    }
  }

  /// Memicu pemindaian wajah asli saat ini juga dari kamera aktif -> Firebase RTDB
  Future<void> _handleScanFaceNow() async {
    if (_isScanningFace) return;
    setState(() => _isScanningFace = true);

    final result = await _apiService.scanPresensiKamera();
    if (!mounted) return;
    setState(() => _isScanningFace = false);

    final status = (result['status'] ?? '').toString();
    final pesan = (result['pesan'] ?? 'Pemindaian selesai.').toString();

    if (status == 'success' && result['mahasiswa'] is Map) {
      final mhsMap = Map<String, dynamic>.from(result['mahasiswa'] as Map);
      await _presensiService.syncFromBackendCameraDetections([mhsMap]);
      if (!mounted) return;

      final sim = result['metrik_kemiripan'] is Map
          ? (result['metrik_kemiripan']['cosine_similarity'] ?? 0)
          : 0;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('$pesan (Kemiripan: $sim)'),
          backgroundColor: const Color(0xFF10B981),
          behavior: SnackBarBehavior.floating,
        ),
      );
      _fetchLiveCameraFrame();
    } else if (status == 'unrecognized') {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(pesan),
          backgroundColor: const Color(0xFFF59E0B),
          behavior: SnackBarBehavior.floating,
        ),
      );
    } else {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(pesan),
          backgroundColor: const Color(0xFFDC2626),
          behavior: SnackBarBehavior.floating,
        ),
      );
    }
  }

  /// Konfirmasi dosen bila mahasiswa sebelumnya berstatus manual (Sakit/Izin) namun wajahnya
  /// terdeteksi asli oleh kamera AI (Prompt H)
  Future<void> _confirmManualOverrideFromCamera(
    MahasiswaPresensi student,
    Map<String, dynamic> detection,
  ) async {
    final bool? confirm = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        title: const Row(
          children: [
            Icon(Icons.help_outline_rounded, color: Color(0xFFF59E0B)),
            SizedBox(width: 8),
            Expanded(
              child: Text(
                'Konfirmasi Kehadiran Wajah Asli',
                style: TextStyle(fontSize: 15.5, fontWeight: FontWeight.bold),
              ),
            ),
          ],
        ),
        content: Text(
          'Mahasiswa ${student.nama} (${student.nim}) sebelumnya berstatus ${student.status}.\n\n'
          'Kamera AI mendeteksi wajah asli di kelas pada ${detection['jam'] ?? 'saat ini'}. '
          'Apakah Anda ingin memperbarui statusnya menjadi Hadir?',
          style: const TextStyle(fontSize: 13, color: Color(0xFF475569)),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Pertahankan Status'),
          ),
          ElevatedButton(
            onPressed: () => Navigator.pop(ctx, true),
            style: ElevatedButton.styleFrom(
              backgroundColor: const Color(0xFF1E3A8A),
              foregroundColor: Colors.white,
            ),
            child: const Text('Perbarui ke Hadir'),
          ),
        ],
      ),
    );

    if (confirm == true) {
      final captureUrl = (detection['capture_url'] ?? '').toString();
      await _presensiService.handleAutomaticPresence(
        studentId: student.nim,
        capturedAt: DateTime.now(),
        imageUrl: captureUrl,
        forceOverrideIfManual: true,
      );
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Status ${student.nama} diperbarui menjadi Hadir.'),
            backgroundColor: const Color(0xFF10B981),
            behavior: SnackBarBehavior.floating,
          ),
        );
      }
    }
  }

  /// Reset sesi hari ini agar bersih dari data lama/dummy -> semua mahasiswa jadi Alpha
  Future<void> _handleResetSession() async {
    final bool? ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        title: const Row(
          children: [
            Icon(Icons.restart_alt_rounded, color: Color(0xFFDC2626)),
            SizedBox(width: 8),
            Text(
              'Reset Sesi Presensi?',
              style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
            ),
          ],
        ),
        content: const Text(
          'Semua status kehadiran mahasiswa hari ini di Firebase dan server kamera akan dikembalikan ke Alpha (belum terdeteksi) untuk memulai sesi presensi real-time baru.',
          style: TextStyle(fontSize: 13, color: Color(0xFF475569)),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Batal'),
          ),
          ElevatedButton(
            onPressed: () => Navigator.pop(ctx, true),
            style: ElevatedButton.styleFrom(
              backgroundColor: const Color(0xFFDC2626),
              foregroundColor: Colors.white,
            ),
            child: const Text('Reset ke Alpha'),
          ),
        ],
      ),
    );

    if (ok != true) return;
    _promptedManualNims.clear();
    await _presensiService.resetTodaySession();
    await _apiService.resetPresensiBackend();

    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text(
            'Sesi presensi hari ini direset. Arahkan wajah ke kamera untuk presensi real-time.',
          ),
          backgroundColor: Color(0xFF1E3A8A),
          behavior: SnackBarBehavior.floating,
        ),
      );
    }
  }

  void _showServerUrlDialog() {
    final controller = TextEditingController(text: _apiService.baseUrl);
    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        title: const Text(
          'URL Server Kamera AI',
          style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
        ),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'Masukkan alamat FastAPI laptop (contoh: http://127.0.0.1:8000 untuk Chrome, atau http://192.168.x.x:8000 untuk HP di Wi-Fi sama):',
              style: TextStyle(fontSize: 12, color: Color(0xFF64748B)),
            ),
            const SizedBox(height: 10),
            TextField(
              controller: controller,
              decoration: InputDecoration(
                hintText: 'http://127.0.0.1:8000',
                border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              ),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('Batal'),
          ),
          ElevatedButton(
            onPressed: () {
              _apiService.updateBaseUrl(controller.text);
              Navigator.pop(ctx);
              _syncFromCameraBackend();
              _fetchLiveCameraFrame();
              ScaffoldMessenger.of(context).showSnackBar(
                SnackBar(
                  content: Text('Server kamera diatur ke ${_apiService.baseUrl}'),
                  behavior: SnackBarBehavior.floating,
                ),
              );
            },
            style: ElevatedButton.styleFrom(
              backgroundColor: const Color(0xFF1E3A8A),
              foregroundColor: Colors.white,
            ),
            child: const Text('Simpan'),
          ),
        ],
      ),
    );
  }

  void _openUploadSheet(MahasiswaPresensi student, String status) async {
    final res = await UploadEvidenceSheet.show(
      context,
      student: student,
      targetStatus: status,
    );
    if (res == true && mounted) {
      // Data otomatis sinkron via listener Firebase RTDB
    }
  }

  void _openDetail(MahasiswaPresensi student) {
    Navigator.push(
      context,
      MaterialPageRoute(
        builder: (context) => StudentDetailHistoryScreen(student: student),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final totalTerdaftar = _students.length;
    final totalHadir = _students.where((m) => m.isHadir).length;
    final totalTerlambat = _students.where((m) => m.isTerlambat).length;
    final totalSakit = _students.where((m) => m.isSakit).length;
    final totalIzin = _students.where((m) => m.isIzin).length;
    final totalAlpha = _students.where((m) => m.isAlpha).length;
    final totalTertidur = _students.where((m) => m.isTertidur).length;

    return Scaffold(
      backgroundColor: const Color(0xFFF4F6F9),
      appBar: AppBar(
        title: const Text(
          'Presensi Wajah Real-Time',
          style: TextStyle(
            color: Color(0xFF1E293B),
            fontSize: 18,
            fontWeight: FontWeight.bold,
          ),
        ),
        backgroundColor: Colors.white,
        elevation: 0.5,
        actions: [
          IconButton(
            icon: const Icon(Icons.settings_ethernet_rounded, color: Color(0xFF475569)),
            tooltip: 'Atur URL Server Kamera AI',
            onPressed: _showServerUrlDialog,
          ),
          IconButton(
            icon: const Icon(Icons.restart_alt_rounded, color: Color(0xFFDC2626)),
            tooltip: 'Reset Sesi Hari Ini (Alpha)',
            onPressed: _handleResetSession,
          ),
          IconButton(
            icon: const Icon(Icons.refresh_rounded, color: Color(0xFF1E3A8A)),
            tooltip: 'Sinkronisasi Ulang',
            onPressed: () {
              _syncFromCameraBackend();
              _fetchLiveCameraFrame();
            },
          ),
        ],
      ),
      floatingActionButton: FloatingActionButton.extended(
        backgroundColor: const Color(0xFF1E3A8A),
        foregroundColor: Colors.white,
        icon: const Icon(Icons.person_add_alt_1_rounded),
        label: const Text('Registrasi Wajah'),
        onPressed: () {
          Navigator.push(
            context,
            MaterialPageRoute(
              builder: (context) => const RegistrasiWajahScreen(),
            ),
          );
        },
      ),
      body: _isLoading
          ? const Center(child: CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: () async {
                await _syncFromCameraBackend();
                await _fetchLiveCameraFrame();
              },
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 16.0, vertical: 12.0),
                child: Column(
                  children: [
                    // Kartu Statistik Ringkasan Presensi
                    Container(
                      padding: const EdgeInsets.all(14),
                      decoration: BoxDecoration(
                        gradient: const LinearGradient(
                          colors: [Color(0xFF1E3A8A), Color(0xFF2563EB)],
                          begin: Alignment.topLeft,
                          end: Alignment.bottomRight,
                        ),
                        borderRadius: BorderRadius.circular(16),
                        boxShadow: [
                          BoxShadow(
                            color: const Color(0xFF1E3A8A).withValues(alpha: 0.25),
                            blurRadius: 10,
                            offset: const Offset(0, 4),
                          ),
                        ],
                      ),
                      child: Column(
                        children: [
                          Row(
                            mainAxisAlignment: MainAxisAlignment.spaceAround,
                            children: [
                              _buildStatItem('Terdaftar', '$totalTerdaftar Mhs'),
                              Container(width: 1, height: 28, color: Colors.white24),
                              _buildStatItem('Hadir', '$totalHadir Mhs'),
                              Container(width: 1, height: 28, color: Colors.white24),
                              _buildStatItem('Terlambat', '$totalTerlambat Mhs'),
                            ],
                          ),
                          const SizedBox(height: 8),
                          const Divider(height: 1, color: Colors.white24),
                          const SizedBox(height: 8),
                          Row(
                            mainAxisAlignment: MainAxisAlignment.spaceAround,
                            children: [
                              _buildStatItem('Sakit/Izin', '${totalSakit + totalIzin} Mhs'),
                              Container(width: 1, height: 24, color: Colors.white24),
                              _buildStatItem('Alpha', '$totalAlpha Mhs'),
                              Container(width: 1, height: 24, color: Colors.white24),
                              _buildStatItem('Tertidur', '$totalTertidur Mhs',
                                  isAlert: totalTertidur > 0),
                            ],
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 10),

                    // Panel Kamera AI Real-Time (Wajah Asli -> Firebase RTDB)
                    _buildLiveCameraAttendancePanel(),
                    const SizedBox(height: 10),

                    // Kotak Pencarian Real-time
                    TextField(
                      controller: _searchController,
                      decoration: InputDecoration(
                        hintText: 'Cari mahasiswa berdasarkan nama, NIM, atau status...',
                        hintStyle: const TextStyle(fontSize: 12.5, color: Color(0xFF94A3B8)),
                        prefixIcon: const Icon(Icons.search_rounded,
                            color: Color(0xFF64748B), size: 20),
                        suffixIcon: _searchController.text.isNotEmpty
                            ? IconButton(
                                icon: const Icon(Icons.clear_rounded, size: 18),
                                onPressed: () => _searchController.clear(),
                              )
                            : null,
                        filled: true,
                        fillColor: Colors.white,
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(12),
                          borderSide: BorderSide.none,
                        ),
                        contentPadding: const EdgeInsets.symmetric(
                            vertical: 11, horizontal: 16),
                      ),
                    ),
                    const SizedBox(height: 8),

                    // Daftar Card Mahasiswa (Terhubung Real-Time ke Firebase RTDB)
                    Expanded(
                      child: _filteredStudents.isEmpty
                          ? const Center(
                              child: Text(
                                'Belum ada data mahasiswa yang sesuai pencarian.',
                                style: TextStyle(
                                  color: Color(0xFF94A3B8),
                                  fontSize: 13,
                                ),
                              ),
                            )
                          : ListView.builder(
                              padding: const EdgeInsets.only(bottom: 72),
                              itemCount: _filteredStudents.length,
                              itemBuilder: (context, index) {
                                final student = _filteredStudents[index];

                                return StudentCard(
                                  student: student,
                                  onTap: () => _openDetail(student),
                                  onSakitPressed: () =>
                                      _openUploadSheet(student, 'Sakit'),
                                  onDispensasiPressed: () =>
                                      _openUploadSheet(student, 'Izin'),
                                );
                              },
                            ),
                    ),
                  ],
                ),
              ),
            ),
    );
  }

  Widget _buildLiveCameraAttendancePanel() {
    final statusColor = _isCameraOnline
        ? (_isSimulationMode ? const Color(0xFFF59E0B) : const Color(0xFF10B981))
        : const Color(0xFF94A3B8);

    final statusLabel = !_isCameraOnline
        ? 'Kamera Backend Offline'
        : (_isSimulationMode
            ? 'Kamera Hardware Tidak Terdeteksi'
            : 'Kamera AI Live Aktif (${_cameraFps.toStringAsFixed(0)} FPS)');

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(
          color: _isCameraOnline
              ? const Color(0xFFBFDBFE)
              : const Color(0xFFE2E8F0),
        ),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: 0.04),
            blurRadius: 6,
            offset: const Offset(0, 2),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          // Baris Status & Tombol Aksi
          Row(
            children: [
              Container(
                width: 9,
                height: 9,
                decoration: BoxDecoration(
                  color: statusColor,
                  shape: BoxShape.circle,
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Flexible(
                          child: Text(
                            statusLabel,
                            style: const TextStyle(
                              fontSize: 12.5,
                              fontWeight: FontWeight.bold,
                              color: Color(0xFF1E293B),
                            ),
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                        if (_isCudaActive) ...[
                          const SizedBox(width: 6),
                          Container(
                            padding: const EdgeInsets.symmetric(
                                horizontal: 6, vertical: 2),
                            decoration: BoxDecoration(
                              color: const Color(0xFFDCFCE7),
                              borderRadius: BorderRadius.circular(6),
                            ),
                            child: const Text(
                              'CUDA',
                              style: TextStyle(
                                fontSize: 9.5,
                                fontWeight: FontWeight.bold,
                                color: Color(0xFF15803D),
                              ),
                            ),
                          ),
                        ],
                      ],
                    ),
                    if (_lastRecognized != null)
                      Text(
                        'Terakhir dikenali: ${_lastRecognized!['nama']} • ${_lastRecognized!['jam']}',
                        style: const TextStyle(
                          fontSize: 11,
                          color: Color(0xFF059669),
                          fontWeight: FontWeight.w500,
                        ),
                        overflow: TextOverflow.ellipsis,
                      )
                    else
                      const Text(
                        'Otomatis mengenali wajah asli & sinkron ke Firebase RTDB',
                        style: TextStyle(
                          fontSize: 11,
                          color: Color(0xFF64748B),
                        ),
                        overflow: TextOverflow.ellipsis,
                      ),
                  ],
                ),
              ),
              const SizedBox(width: 6),
              // Tombol Pilih Kamera (Cam 1 Eksternal / Cam 0 Laptop)
              PopupMenuButton<int>(
                tooltip: 'Pilih Kamera (Eksternal / Laptop)',
                onSelected: (idx) async {
                  final messenger = ScaffoldMessenger.of(context);
                  final res = await _apiService.startCamera(cameraIndex: idx == -1 ? null : idx);
                  if (!mounted) return;
                  messenger.showSnackBar(
                    SnackBar(
                      content: Text((res['pesan'] ?? 'Mengalihkan kamera...').toString()),
                      backgroundColor: res['camera_connected'] == true
                          ? const Color(0xFF10B981)
                          : const Color(0xFFF59E0B),
                      behavior: SnackBarBehavior.floating,
                    ),
                  );
                  _syncFromCameraBackend();
                  _fetchLiveCameraFrame();
                },
                itemBuilder: (_) => const [
                  PopupMenuItem(value: 1, child: Text('Webcam Eksternal (Index 1)')),
                  PopupMenuItem(value: 0, child: Text('Webcam Laptop (Index 0)')),
                  PopupMenuItem(value: 2, child: Text('Webcam USB Lain (Index 2)')),
                  PopupMenuItem(value: -1, child: Text('Deteksi Otomatis')),
                ],
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
                  decoration: BoxDecoration(
                    color: const Color(0xFFF1F5F9),
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: const Icon(
                    Icons.cameraswitch_rounded,
                    size: 18,
                    color: Color(0xFF1E3A8A),
                  ),
                ),
              ),
              const SizedBox(width: 6),
              // Tombol Tampilkan / Sembunyikan Live Camera
              InkWell(
                onTap: () {
                  setState(() => _showLiveCamera = !_showLiveCamera);
                  if (_showLiveCamera) _fetchLiveCameraFrame();
                },
                borderRadius: BorderRadius.circular(8),
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
                  decoration: BoxDecoration(
                    color: const Color(0xFFF1F5F9),
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Icon(
                    _showLiveCamera
                        ? Icons.videocam_rounded
                        : Icons.videocam_off_rounded,
                    size: 18,
                    color: const Color(0xFF1E3A8A),
                  ),
                ),
              ),
              const SizedBox(width: 6),
              // Tombol Pindai Wajah Asli Sekarang
              ElevatedButton.icon(
                onPressed: _isScanningFace ? null : _handleScanFaceNow,
                icon: _isScanningFace
                    ? const SizedBox(
                        width: 13,
                        height: 13,
                        child: CircularProgressIndicator(
                          strokeWidth: 2,
                          color: Colors.white,
                        ),
                      )
                    : const Icon(Icons.face_retouching_natural_rounded, size: 15),
                label: Text(
                  _isScanningFace ? 'Memindai...' : 'Pindai',
                  style: const TextStyle(fontSize: 11.5, fontWeight: FontWeight.bold),
                ),
                style: ElevatedButton.styleFrom(
                  backgroundColor: const Color(0xFF1E3A8A),
                  foregroundColor: Colors.white,
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                  minimumSize: Size.zero,
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(8),
                  ),
                ),
              ),
            ],
          ),

          // Pratinjau Live Kamera Asli
          if (_showLiveCamera) ...[
            const SizedBox(height: 10),
            ClipRRect(
              borderRadius: BorderRadius.circular(10),
              child: Container(
                height: 165,
                color: const Color(0xFF0F172A),
                child: _liveFrameBytes != null
                    ? Stack(
                        fit: StackFit.expand,
                        children: [
                          Image.memory(
                            _liveFrameBytes!,
                            fit: BoxFit.cover,
                            gaplessPlayback: true,
                          ),
                          Positioned(
                            right: 8,
                            bottom: 8,
                            child: Container(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: Colors.black.withValues(alpha: 0.65),
                                borderRadius: BorderRadius.circular(6),
                              ),
                              child: const Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Icon(Icons.fiber_manual_record,
                                      color: Color(0xFFEF4444), size: 9),
                                  SizedBox(width: 4),
                                  Text(
                                    'LIVE FACE SCAN',
                                    style: TextStyle(
                                      color: Colors.white,
                                      fontSize: 9.5,
                                      fontWeight: FontWeight.bold,
                                      letterSpacing: 0.5,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                        ],
                      )
                    : Center(
                        child: Padding(
                          padding: const EdgeInsets.all(14.0),
                          child: Column(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              const Icon(Icons.videocam_off_outlined,
                                  color: Colors.white54, size: 30),
                              const SizedBox(height: 6),
                              const Text(
                                'Menunggu feed kamera dari Backend FastAPI...',
                                style: TextStyle(
                                    color: Colors.white70, fontSize: 11.5),
                                textAlign: TextAlign.center,
                              ),
                              const SizedBox(height: 2),
                              Text(
                                'Server: ${_apiService.baseUrl}',
                                style: const TextStyle(
                                    color: Colors.white38, fontSize: 10),
                                overflow: TextOverflow.ellipsis,
                              ),
                            ],
                          ),
                        ),
                      ),
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildStatItem(String label, String value, {bool isAlert = false}) {
    return Column(
      children: [
        Text(
          value,
          style: TextStyle(
            color: isAlert ? const Color(0xFFFCA5A5) : Colors.white,
            fontSize: 13.5,
            fontWeight: FontWeight.bold,
          ),
        ),
        const SizedBox(height: 2),
        Text(
          label,
          style: TextStyle(
            color: isAlert ? const Color(0xFFFCA5A5) : Colors.white70,
            fontSize: 10.5,
          ),
        ),
      ],
    );
  }
}
