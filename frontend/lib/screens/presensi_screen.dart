import 'dart:async';
import 'package:flutter/material.dart';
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
  Timer? _backendSyncTimer;
  final Set<String> _promptedManualNims = {};
  final Set<String> _notifiedPresentNims = {};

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

    // Sinkronisasi background hasil deteksi wajah asli dari live cam halaman utama -> Firebase RTDB
    _syncFromCameraBackend();
    _backendSyncTimer = Timer.periodic(
      const Duration(seconds: 2),
      (_) => _syncFromCameraBackend(),
    );
  }

  @override
  void dispose() {
    _backendSyncTimer?.cancel();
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

  /// Sinkronisasi diam-diam (background) hasil scan wajah asli dari live cam
  /// agar kartu presensi mahasiswa otomatis berubah menjadi Valid Hadir & tersimpan di Firebase.
  Future<void> _syncFromCameraBackend() async {
    final res = await _apiService.getPresensiBackendRaw();
    if (!mounted || res == null) return;

    final rawList = res['daftar_mahasiswa'];
    final List<Map<String, dynamic>> backendStudents = rawList is List
        ? rawList
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList()
        : [];

    if (backendStudents.isEmpty) return;

    final prevAlphaNims = _students
        .where((s) => s.isAlpha)
        .map((s) => s.nim)
        .toSet();

    final pendingOverrides =
        await _presensiService.syncFromBackendCameraDetections(backendStudents);
    if (!mounted) return;

    for (final raw in backendStudents) {
      final nim = (raw['nim'] ?? '').toString();
      final status = (raw['status'] ?? '').toString();
      final nama = (raw['nama'] ?? nim).toString();
      if (prevAlphaNims.contains(nim) &&
          (status == 'Hadir' || status == 'Terlambat') &&
          !_notifiedPresentNims.contains(nim)) {
        _notifiedPresentNims.add(nim);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('✅ Valid $status: $nama ($nim) terdeteksi kamera!'),
            backgroundColor: const Color(0xFF10B981),
            behavior: SnackBarBehavior.floating,
          ),
        );
      }
    }

    for (final item in pendingOverrides) {
      final student = item['student'] as MahasiswaPresensi;
      final det = item['detection'] as Map<String, dynamic>;
      if (!_promptedManualNims.contains(student.nim)) {
        _promptedManualNims.add(student.nim);
        await _confirmManualOverrideFromCamera(student, det);
      }
    }
  }

  /// Konfirmasi dosen bila mahasiswa sebelumnya berstatus manual (Sakit/Izin) namun wajahnya
  /// terdeteksi asli oleh live cam (Prompt H)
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
                'Konfirmasi Kehadiran',
                style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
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
          'Semua status kehadiran mahasiswa hari ini di Firebase dan server akan dikembalikan ke Alpha untuk memulai sesi presensi baru.',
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
    _notifiedPresentNims.clear();
    // Reset backend LEBIH DULU agar polling tidak menarik kembali bukti presensi awal
    await _apiService.resetPresensiBackend();
    await _presensiService.resetTodaySession();

    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Sesi presensi hari ini direset ke Alpha.'),
          backgroundColor: Color(0xFF1E3A8A),
          behavior: SnackBarBehavior.floating,
        ),
      );
    }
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
          'Presensi & Profil Mahasiswa',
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
            icon: const Icon(Icons.restart_alt_rounded, color: Color(0xFFDC2626)),
            tooltip: 'Reset Sesi Hari Ini (Alpha)',
            onPressed: _handleResetSession,
          ),
          IconButton(
            icon: const Icon(Icons.refresh_rounded, color: Color(0xFF1E3A8A)),
            tooltip: 'Sinkronisasi Ulang',
            onPressed: _syncFromCameraBackend,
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
              onRefresh: _syncFromCameraBackend,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 16.0, vertical: 12.0),
                child: Column(
                  children: [
                    // Kartu Statistik Ringkasan Presensi
                    Container(
                      padding: const EdgeInsets.all(16),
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
                              Container(width: 1, height: 32, color: Colors.white24),
                              _buildStatItem('Hadir', '$totalHadir Mhs'),
                              Container(width: 1, height: 32, color: Colors.white24),
                              _buildStatItem('Terlambat', '$totalTerlambat Mhs'),
                            ],
                          ),
                          const SizedBox(height: 10),
                          const Divider(height: 1, color: Colors.white24),
                          const SizedBox(height: 10),
                          Row(
                            mainAxisAlignment: MainAxisAlignment.spaceAround,
                            children: [
                              _buildStatItem('Sakit/Izin', '${totalSakit + totalIzin} Mhs'),
                              Container(width: 1, height: 28, color: Colors.white24),
                              _buildStatItem('Alpha', '$totalAlpha Mhs'),
                              Container(width: 1, height: 28, color: Colors.white24),
                              _buildStatItem('Tertidur', '$totalTertidur Mhs',
                                  isAlert: totalTertidur > 0),
                            ],
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 12),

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
                            vertical: 12, horizontal: 16),
                      ),
                    ),
                    const SizedBox(height: 10),

                    // Daftar Card Mahasiswa (Terhubung Real-Time ke Live Cam Utama & Firebase)
                    Expanded(
                      child: _filteredStudents.isEmpty
                          ? const Center(
                              child: Text(
                                'Tidak ada mahasiswa yang sesuai dengan pencarian.',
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

  Widget _buildStatItem(String label, String value, {bool isAlert = false}) {
    return Column(
      children: [
        Text(
          value,
          style: TextStyle(
            color: isAlert ? const Color(0xFFFCA5A5) : Colors.white,
            fontSize: 14,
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
