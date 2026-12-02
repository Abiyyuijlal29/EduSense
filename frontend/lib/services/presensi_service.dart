import 'dart:async';
import 'package:flutter/foundation.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_database/firebase_database.dart';
import 'package:intl/intl.dart';
import '../models/mahasiswa.dart';
import '../models/attendance_history.dart';

/// Konstanta Batas Validasi Tidur (Prompt 4): 10 Menit
/// Mudah diubah melalui konfigurasi konstan ini.
const int kSleepThresholdMinutes = 10;

class PresensiService {
  static final PresensiService _instance = PresensiService._internal();
  factory PresensiService() => _instance;
  PresensiService._internal();

  static const String _dbUrl =
      'https://classvision-iot-default-rtdb.asia-southeast1.firebasedatabase.app';
  static const Duration _timeout = Duration(seconds: 6);

  // Konstanta Batas Keterlambatan: 15 menit setelah jam mulai kelas (07:30 WIB)
  int lateThresholdMinutes = 15;
  String classStartTimeStr = '07:30';

  // Ambang batas validasi tidur 10 menit (Prompt 4)
  static const int sleepThresholdMinutes = kSleepThresholdMinutes;

  /// Logika Validasi Tidur (Prompt 4):
  /// Fungsi tersendiri dengan threshold 10 menit yang mudah diubah.
  /// Status ini menjadi sumber data untuk Prompt 9.
  static bool isSleepValid(int accumulatedMinutes) {
    return accumulatedMinutes >= kSleepThresholdMinutes;
  }

  FirebaseDatabase? get _db {
    try {
      return FirebaseDatabase.instanceFor(
        app: Firebase.app(),
        databaseURL: _dbUrl,
      );
    } catch (e) {
      debugPrint('[PresensiService] Firebase instance not ready: $e');
      return null;
    }
  }

  String get _todayKey => DateFormat('yyyy-MM-dd').format(DateTime.now());

  // Cache lokal untuk reaktivitas & fallback offline
  final Map<String, MahasiswaPresensi> _studentCache = {};
  final StreamController<List<MahasiswaPresensi>> _streamController =
      StreamController<List<MahasiswaPresensi>>.broadcast();

  Stream<List<MahasiswaPresensi>> get studentsStream =>
      _streamController.stream;

  List<MahasiswaPresensi> get currentStudents =>
      _studentCache.values.toList();

  bool _isListening = false;
  bool _isResetting = false;
  int _lastResetEpochMs = 0;
  Timer? _sleepTicker;
  final Completer<void> _initialLoadCompleter = Completer<void>();

  void _completeInitialLoad() {
    if (!_initialLoadCompleter.isCompleted) {
      _initialLoadCompleter.complete();
    }
  }

  void init() {
    if (_isListening) return;
    _isListening = true;
    _setupInitialDataAndListener();
    _startSleepTicker();
    checkAndRollOverDailySleepReport();
  }

  void dispose() {
    _sleepTicker?.cancel();
  }

  void _setupInitialDataAndListener() {
    final db = _db;
    if (db == null) {
      _loadDefaultSeedData();
      _completeInitialLoad();
      return;
    }

    try {
      final ref = db.ref('presensi/$_todayKey/mahasiswa');
      ref.onValue.listen((event) async {
        if (_isResetting) return;
        if (!event.snapshot.exists || event.snapshot.value == null) {
          await _seedInitialFirebaseData();
          _completeInitialLoad();
          return;
        }

        final raw = event.snapshot.value;
        if (raw is Map) {
          final Map<String, MahasiswaPresensi> updated = {};
          bool foundLegacyDummy = false;
          for (var entry in raw.entries) {
            final val = entry.value;
            if (val is Map) {
              final studentMap = Map<String, dynamic>.from(val);
              final student = MahasiswaPresensi.fromJson(studentMap);
              // Deteksi sisa data dummy lama (foto unsplash) di Firebase -> bersihkan ke Alpha
              if (student.lastCaptureUrl != null &&
                  student.lastCaptureUrl!.contains('images.unsplash.com')) {
                foundLegacyDummy = true;
                final cleaned = MahasiswaPresensi(
                  nim: student.nim,
                  nama: student.nama,
                  jamKehadiran: '-',
                  jamKejadianTerakhir: '-',
                  status: 'Alpha',
                  aktivitasTerakhir: 'Menunggu Deteksi Kamera',
                  lastCaptureUrl: null,
                  totalTidurMenitHariIni: 0,
                  lastReportDate: _todayKey,
                );
                updated[cleaned.nim] = cleaned;
              } else {
                updated[student.nim] = student;
              }
            }
          }
          _studentCache.clear();
          _studentCache.addAll(updated);
          _notifyListeners();
          _completeInitialLoad();
          if (foundLegacyDummy) {
            for (final m in updated.values) {
              await _syncStudentToFirebase(m);
            }
          }
        } else {
          _completeInitialLoad();
        }
      }, onError: (e) {
        debugPrint('[PresensiService] onValue error: $e');
        if (_studentCache.isEmpty) {
          _loadDefaultSeedData();
        }
        _completeInitialLoad();
      });
    } catch (e) {
      debugPrint('[PresensiService] setupListener error: $e');
      _loadDefaultSeedData();
      _completeInitialLoad();
    }
  }

  void _notifyListeners() {
    _streamController.add(currentStudents);
  }

  // ===========================================================================
  // 1. INISIALISASI ROSTER MAHASISWA ASLI (DEFAULT ALPHA — TANPA DATA DUMMY)
  // ===========================================================================
  Future<List<MahasiswaPresensi>> _loadRegisteredRosterAlpha() async {
    final Map<String, MahasiswaPresensi> roster = {};
    final db = _db;

    // 1. Muat mahasiswa terdaftar dari node Firebase 'mahasiswa' & 'registrasi_wajah'
    if (db != null) {
      for (final node in ['mahasiswa', 'registrasi_wajah']) {
        try {
          final snap = await db.ref(node).get().timeout(_timeout);
          if (snap.exists && snap.value is Map) {
            final map = snap.value as Map;
            for (final entry in map.entries) {
              if (entry.value is Map) {
                final m = Map<String, dynamic>.from(entry.value as Map);
                final nim = (m['nim'] ?? entry.key).toString().trim();
                final nama = (m['nama'] ?? nim).toString().trim();
                if (nim.isNotEmpty) {
                  roster[nim] = MahasiswaPresensi(
                    nim: nim,
                    nama: nama,
                    jamKehadiran: '-',
                    jamKejadianTerakhir: '-',
                    status: 'Alpha',
                    aktivitasTerakhir: 'Menunggu Deteksi Kamera',
                    lastCaptureUrl: null,
                    totalTidurMenitHariIni: 0,
                    lastReportDate: _todayKey,
                  );
                }
              }
            }
          }
        } catch (e) {
          debugPrint('[PresensiService] Gagal baca node $node: $e');
        }
      }
    }

    // 2. Pastikan 4 mahasiswa yang ada pada database wajah (dataset_absensi) juga terdaftar
    const fallbackRegistered = [
      ('E41241919', 'Abiyyu Ijlal Rasib Novamatin'),
      ('E41241859', 'Adelia Hanifa Saharani'),
      ('E41242025', 'Muhammad Rahamadhani'),
      ('E41242065', 'Muhammad Akbar Ellia Menang'),
    ];

    for (final (nim, nama) in fallbackRegistered) {
      roster.putIfAbsent(
        nim,
        () => MahasiswaPresensi(
          nim: nim,
          nama: nama,
          jamKehadiran: '-',
          jamKejadianTerakhir: '-',
          status: 'Alpha',
          aktivitasTerakhir: 'Menunggu Deteksi Kamera',
          lastCaptureUrl: null,
          totalTidurMenitHariIni: 0,
          lastReportDate: _todayKey,
        ),
      );
    }

    final list = roster.values.toList()
      ..sort((a, b) => a.nim.compareTo(b.nim));
    return list;
  }

  Future<void> _seedInitialFirebaseData() async {
    final roster = await _loadRegisteredRosterAlpha();
    for (var m in roster) {
      _studentCache[m.nim] = m;
      await _syncStudentToFirebase(m);
    }
    _notifyListeners();
  }

  void _loadDefaultSeedData() {
    if (_studentCache.isNotEmpty) return;
    const fallbackRegistered = [
      ('E41241919', 'Abiyyu Ijlal Rasib Novamatin'),
      ('E41241859', 'Adelia Hanifa Saharani'),
      ('E41242025', 'Muhammad Rahamadhani'),
      ('E41242065', 'Muhammad Akbar Ellia Menang'),
    ];
    for (final (nim, nama) in fallbackRegistered) {
      _studentCache[nim] = MahasiswaPresensi(
        nim: nim,
        nama: nama,
        jamKehadiran: '-',
        jamKejadianTerakhir: '-',
        status: 'Alpha',
        aktivitasTerakhir: 'Menunggu Deteksi Kamera',
        lastCaptureUrl: null,
        totalTidurMenitHariIni: 0,
        lastReportDate: _todayKey,
      );
    }
    _notifyListeners();
  }

  /// Mendaftarkan mahasiswa baru ke roster presensi hari ini (status awal Alpha)
  /// sehingga langsung muncul di halaman Presensi dan tersimpan di Firebase.
  Future<void> registerNewStudent({
    required String nim,
    required String nama,
  }) async {
    final existing = _studentCache[nim];
    final student = existing ??
        MahasiswaPresensi(
          nim: nim,
          nama: nama,
          jamKehadiran: '-',
          jamKejadianTerakhir: '-',
          status: 'Alpha',
          aktivitasTerakhir: 'Menunggu Deteksi Kamera',
          lastCaptureUrl: null,
          totalTidurMenitHariIni: 0,
          lastReportDate: _todayKey,
        );
    final updated = existing != null ? existing.copyWith(nama: nama) : student;
    _studentCache[nim] = updated;
    _notifyListeners();
    await _syncStudentToFirebase(updated);
  }

  /// Reset sesi presensi hari ini: bersihkan data lama/bukti awal di Firebase dan kembalikan semua mahasiswa ke Alpha.
  Future<void> resetTodaySession() async {
    _isResetting = true;
    _lastResetEpochMs = DateTime.now().millisecondsSinceEpoch;
    try {
      final roster = await _loadRegisteredRosterAlpha();
      _studentCache.clear();
      for (final m in roster) {
        _studentCache[m.nim] = m;
      }
      _notifyListeners();

      final db = _db;
      if (db != null) {
        try {
          final Map<String, dynamic> payload = {};
          for (final m in roster) {
            payload[m.nim] = m.toJson();
          }
          await db.ref('presensi/$_todayKey/mahasiswa').set(payload).timeout(_timeout);
          // Hapus juga riwayat bukti presensi awal dari sesi sebelumnya agar tidak muncul kembali
          await db.ref('riwayat_presensi').remove().timeout(_timeout);
        } catch (e) {
          debugPrint('[PresensiService] resetTodaySession Firebase error: $e');
        }
      }
      // Tahan kunci reset 1.5 detik agar respon polling lama yang masih di jalan diabaikan
      await Future.delayed(const Duration(milliseconds: 1500));
    } finally {
      _lastResetEpochMs = DateTime.now().millisecondsSinceEpoch;
      _isResetting = false;
    }
  }

  /// Sinkronisasi hasil deteksi wajah asli dari kamera Backend AI (GPU CUDA + MobileFaceNet)
  /// ke cache lokal sekaligus menulisnya langsung ke Firebase RTDB menggunakan sesi login dosen.
  /// Mengembalikan daftar mahasiswa yang berstatus manual override (Sakit/Izin) namun wajahnya
  /// terdeteksi kamera agar UI dapat meminta konfirmasi dosen (Prompt H).
  Future<List<Map<String, dynamic>>> syncFromBackendCameraDetections(
    List<Map<String, dynamic>> backendStudents,
  ) async {
    final List<Map<String, dynamic>> pendingManualConfirmations = [];
    if (_isResetting) return pendingManualConfirmations;
    if (!_isListening) init();
    await _initialLoadCompleter.future.timeout(
      const Duration(seconds: 3),
      onTimeout: () {},
    );
    if (_isResetting) return pendingManualConfirmations;
    bool changed = false;

    for (final raw in backendStudents) {
      if (_isResetting) break;
      final nim = (raw['nim'] ?? '').toString().trim();
      if (nim.isEmpty) continue;

      final existing = _studentCache[nim];
      final incoming = MahasiswaPresensi.fromJson(raw);

      // Abaikan data deteksi dari backend yang berasal dari SEBELUM tombol Reset Sesi ditekan
      final double detEpochSec = (raw['detected_at_epoch'] is num)
          ? (raw['detected_at_epoch'] as num).toDouble()
          : 0.0;
      final int detEpochMs = (detEpochSec * 1000).round();
      final bool isPreResetDetection = !incoming.isAlpha &&
          _lastResetEpochMs > 0 &&
          (detEpochMs <= _lastResetEpochMs);

      // Pastikan mahasiswa dari database wajah backend tersimpan tanpa menghapus status Hadir yang valid
      if (existing == null) {
        if (!incoming.isAlpha && !isPreResetDetection) {
          _studentCache[nim] = incoming;
          await _syncStudentToFirebase(incoming);
          for (final h in incoming.riwayat) {
            await _saveHistoryItemToFirebase(nim, h);
          }
        } else {
          final cleanNew = incoming.isAlpha
              ? incoming
              : incoming.copyWith(
                  status: 'Alpha',
                  jamKehadiran: '-',
                  jamKejadianTerakhir: '-',
                  aktivitasTerakhir: 'Menunggu Deteksi Kamera',
                  lastCaptureUrl: null,
                  riwayat: const [],
                );
          _studentCache[nim] = cleanNew;
          await _syncStudentToFirebase(cleanNew);
        }
        changed = true;
        continue;
      }

      if (isPreResetDetection) {
        continue;
      }

      // Cek apakah ada deteksi wajah asli pada mahasiswa yang sebelumnya di-override manual (Sakit/Izin)
      if (existing.isManualOverride && raw['pending_camera_detection'] is Map) {
        pendingManualConfirmations.add({
          'student': existing,
          'detection': Map<String, dynamic>.from(raw['pending_camera_detection'] as Map),
        });
        continue;
      }

      // Jangan timpa override manual (Sakit/Izin) dari dosen dengan status Alpha/otomatis
      if (existing.isManualOverride) continue;

      // Hanya sinkronkan jika backend benar-benar mendeteksi kehadiran wajah asli (bukan Alpha)
      if (incoming.isAlpha) continue;

      final hasNewCapture = incoming.lastCaptureUrl != null &&
          incoming.lastCaptureUrl!.isNotEmpty &&
          incoming.lastCaptureUrl != existing.lastCaptureUrl;
      final statusChanged = existing.status != incoming.status && !existing.isTertidur;
      final timeChanged = incoming.jamKejadianTerakhir != existing.jamKejadianTerakhir &&
          incoming.jamKejadianTerakhir != '-';
      final sleepChanged = existing.isSleepingNow != incoming.isSleepingNow ||
          existing.totalTidurMenitHariIni != incoming.totalTidurMenitHariIni;

      if (statusChanged || hasNewCapture || timeChanged || sleepChanged) {
        // Gabungkan riwayat tanpa duplikasi berdasarkan ID
        final Map<String, AttendanceHistoryItem> histMap = {
          for (final h in existing.riwayat) h.id: h,
        };
        final List<AttendanceHistoryItem> newlyAddedHist = [];
        for (final h in incoming.riwayat) {
          if (!histMap.containsKey(h.id)) {
            histMap[h.id] = h;
            newlyAddedHist.add(h);
          }
        }
        final mergedHistory = histMap.values.toList()
          ..sort((a, b) => b.timestamp.compareTo(a.timestamp));

        final mergedSleepMinutes =
            incoming.totalTidurMenitHariIni > existing.totalTidurMenitHariIni
                ? incoming.totalTidurMenitHariIni
                : existing.totalTidurMenitHariIni;

        final updated = existing.copyWith(
          status: existing.isTertidur ? existing.status : incoming.status,
          jamKehadiran: existing.jamKehadiran == '-'
              ? incoming.jamKehadiran
              : existing.jamKehadiran,
          jamKejadianTerakhir: incoming.jamKejadianTerakhir,
          aktivitasTerakhir: incoming.aktivitasTerakhir,
          lastCaptureUrl: (incoming.lastCaptureUrl != null &&
                  incoming.lastCaptureUrl!.isNotEmpty)
              ? incoming.lastCaptureUrl
              : existing.lastCaptureUrl,
          isSleepingNow: incoming.isSleepingNow,
          currentSleepSeconds: incoming.isSleepingNow ? incoming.currentSleepSeconds : 0,
          totalTidurMenitHariIni: mergedSleepMinutes,
          previousStatus: incoming.previousStatus ?? existing.previousStatus,
          hasCapturedThisSession:
              incoming.hasCapturedThisSession || existing.hasCapturedThisSession,
          riwayat: mergedHistory,
          lastReportDate: _todayKey,
        );

        _studentCache[nim] = updated;
        await _syncStudentToFirebase(updated);
        for (final h in newlyAddedHist) {
          await _saveHistoryItemToFirebase(nim, h);
        }
        changed = true;
      }
    }

    if (changed) {
      _notifyListeners();
    }
    return pendingManualConfirmations;
  }

  // ===========================================================================
  // 2. LOGIKA KETERLAMBATAN (POIN C)
  // ===========================================================================
  bool isTimeLate(DateTime time) {
    try {
      final parts = classStartTimeStr.split(':');
      final startHour = int.parse(parts[0]);
      final startMin = int.parse(parts[1]);

      final lateThreshold = DateTime(
        time.year,
        time.month,
        time.day,
        startHour,
        startMin,
      ).add(Duration(minutes: lateThresholdMinutes));

      return time.isAfter(lateThreshold);
    } catch (_) {
      return false;
    }
  }

  // ===========================================================================
  // 3. HADIR VALID DARI CAPTURE CCTV OTOMATIS (POIN B & C)
  // ===========================================================================
  Future<bool> handleAutomaticPresence({
    required String studentId,
    required DateTime capturedAt,
    required String imageUrl,
    bool forceOverrideIfManual = false,
  }) async {
    final student = _studentCache[studentId];
    if (student == null) return false;

    if (student.isManualOverride && !forceOverrideIfManual) {
      return false;
    }

    final isLate = isTimeLate(capturedAt);
    final newStatus = isLate ? 'Terlambat' : 'Hadir';
    final timeStr = DateFormat('HH:mm:ss').format(capturedAt) + ' WIB';

    final historyItem = AttendanceHistoryItem(
      id: 'cctv_${DateTime.now().millisecondsSinceEpoch}',
      studentId: studentId,
      type: newStatus.toLowerCase(),
      timestamp: capturedAt,
      evidenceUrl: imageUrl,
      evidenceType: 'cctv_capture',
      note: isLate
          ? 'Hadir terdeteksi melewati batas toleransi masuk'
          : 'Hadir tepat waktu terverifikasi AI CCTV',
      createdBy: 'system',
    );

    final updatedRiwayat = [historyItem, ...student.riwayat];

    final updated = student.copyWith(
      status: newStatus,
      jamKehadiran: timeStr,
      jamKejadianTerakhir: timeStr,
      lastCaptureUrl: imageUrl,
      isManualOverride: false,
      riwayat: updatedRiwayat,
    );

    _studentCache[studentId] = updated;
    _notifyListeners();
    await _syncStudentToFirebase(updated);
    await _saveHistoryItemToFirebase(studentId, historyItem);
    return true;
  }

  // ===========================================================================
  // 4. OVERRIDE MANUAL DOSEN: SAKIT / DISPENSASI (POIN D)
  // ===========================================================================
  Future<bool> overrideStatusWithEvidence({
    required String studentId,
    required String status,
    required String evidenceUrl,
    required String evidenceType,
    String? note,
    required String dosenNameOrNip,
  }) async {
    final student = _studentCache[studentId];
    if (student == null) return false;

    final now = DateTime.now();
    final timeStr = DateFormat('HH:mm:ss').format(now) + ' WIB';

    final historyItem = AttendanceHistoryItem(
      id: 'doc_${now.millisecondsSinceEpoch}',
      studentId: studentId,
      type: status.toLowerCase(),
      timestamp: now,
      evidenceUrl: evidenceUrl,
      evidenceType: evidenceType,
      note: note ?? 'Pengajuan bukti $status disetujui dosen',
      createdBy: 'dosen',
      dosenNameOrNip: dosenNameOrNip,
    );

    final updatedRiwayat = [historyItem, ...student.riwayat];

    final updated = student.copyWith(
      status: status,
      jamKejadianTerakhir: timeStr,
      isManualOverride: true,
      lastCaptureUrl: evidenceUrl,
      riwayat: updatedRiwayat,
    );

    _studentCache[studentId] = updated;
    _notifyListeners();
    await _syncStudentToFirebase(updated);
    await _saveHistoryItemToFirebase(studentId, historyItem);
    return true;
  }

  // ===========================================================================
  // 5. VALIDASI TIDUR: AKUMULASI 10 MENIT → CAPTURE + CARD MENJADI MERAH (PROMPT 4)
  // ===========================================================================
  void _startSleepTicker() {
    _sleepTicker?.cancel();
    _sleepTicker = Timer.periodic(const Duration(seconds: 1), (_) {
      bool needNotify = false;

      for (var entry in _studentCache.entries) {
        final student = entry.value;
        if (student.isSleepingNow) {
          final newSeconds = student.currentSleepSeconds + 1;
          final accumulatedMin = newSeconds ~/ 60;
          final isValidSleep = isSleepValid(accumulatedMin);

          // Jika mencapai valid tertidur (>= 10 menit) dan belum berstatus Tertidur
          if (isValidSleep && student.status != 'Tertidur') {
            final now = DateTime.now();
            final timeStr = DateFormat('HH:mm:ss').format(now) + ' WIB';
            final captureUrl = student.hasCapturedThisSession
                ? (student.lastCaptureUrl ?? '')
                : '';

            // Simpan 1 capture CCTV per sesi tidur ke riwayat
            final historyItem = AttendanceHistoryItem(
              id: 'sleep_${now.millisecondsSinceEpoch}',
              studentId: student.nim,
              type: 'tidur',
              timestamp: now,
              evidenceUrl: captureUrl,
              evidenceType: 'cctv_capture',
              note:
                  'Valid Tertidur: Akumulasi tidur mencapai $accumulatedMin menit',
              createdBy: 'system',
              durationMinutes: accumulatedMin,
            );

            _studentCache[student.nim] = student.copyWith(
              status: 'Tertidur',
              previousStatus: student.status,
              jamKejadianTerakhir: timeStr,
              currentSleepSeconds: newSeconds,
              hasCapturedThisSession: true,
              riwayat: [historyItem, ...student.riwayat],
            );

            _syncStudentToFirebase(_studentCache[student.nim]!);
            _saveHistoryItemToFirebase(student.nim, historyItem);
            needNotify = true;
          } else {
            // Di bawah 10 menit, card tetap normal statusnya, hanya timer berjalan
            _studentCache[student.nim] =
                student.copyWith(currentSleepSeconds: newSeconds);
            needNotify = true;
          }
        }
      }

      if (needNotify) {
        _notifyListeners();
      }
    });
  }

  /// Memulai atau memperbarui pose tidur mahasiswa dari inferensi sensor/CCTV
  void setStudentSleepingPose({
    required String studentId,
    required bool isSleeping,
    String? cctvImageUrl,
  }) {
    final student = _studentCache[studentId];
    if (student == null) return;

    if (isSleeping) {
      if (!student.isSleepingNow) {
        // Mulai sesi tidur baru
        _studentCache[studentId] = student.copyWith(
          isSleepingNow: true,
          currentSleepSeconds: 0,
          hasCapturedThisSession: false,
          previousStatus: student.status != 'Tertidur'
              ? student.status
              : (student.previousStatus ?? 'Hadir'),
          aktivitasTerakhir: 'Menunduk / Terlelap',
        );
        _notifyListeners();
      }
    } else {
      // Mahasiswa bangun: panggil handler wake up
      recordWakeUpEvent(studentId: studentId);
    }
  }

  /// Mencatat kejadian valid tertidur (akumulasi >= 10 menit) secara langsung
  Future<bool> recordSleepEvent({
    required String studentId,
    required String imageUrl,
    int durationMinutes = 10,
  }) async {
    final student = _studentCache[studentId];
    if (student == null) return false;

    final now = DateTime.now();
    final timeStr = DateFormat('HH:mm:ss').format(now) + ' WIB';

    final historyItem = AttendanceHistoryItem(
      id: 'sleep_${now.millisecondsSinceEpoch}',
      studentId: studentId,
      type: 'tidur',
      timestamp: now,
      evidenceUrl: imageUrl,
      evidenceType: 'cctv_capture',
      note: 'Valid Tertidur: Akumulasi tidur mencapai $durationMinutes menit',
      createdBy: 'system',
      durationMinutes: durationMinutes,
    );

    final updatedRiwayat = [historyItem, ...student.riwayat];

    final updated = student.copyWith(
      status: 'Tertidur',
      previousStatus: student.status != 'Tertidur'
          ? student.status
          : (student.previousStatus ?? 'Hadir'),
      jamKejadianTerakhir: timeStr,
      lastCaptureUrl: imageUrl,
      isSleepingNow: true,
      currentSleepSeconds: durationMinutes * 60,
      totalTidurMenitHariIni:
          student.totalTidurMenitHariIni + durationMinutes,
      aktivitasTerakhir: 'Tertidur / Menunduk ($durationMinutes menit)',
      hasCapturedThisSession: true,
      riwayat: updatedRiwayat,
    );

    _studentCache[studentId] = updated;
    _notifyListeners();
    await _syncStudentToFirebase(updated);
    await _saveHistoryItemToFirebase(studentId, historyItem);
    return true;
  }

  /// Saat mahasiswa bangun:
  /// Timer berhenti, akumulasi tetap tersimpan, dan card kembali normal ke status sebelumnya
  Future<void> recordWakeUpEvent({required String studentId}) async {
    final student = _studentCache[studentId];
    if (student == null) return;

    final sessionMinutes = student.currentSleepMinutes;
    final targetStatus = student.previousStatus ?? 'Hadir';
    final now = DateTime.now();
    final timeStr = DateFormat('HH:mm:ss').format(now) + ' WIB';

    final updated = student.copyWith(
      status: targetStatus,
      isSleepingNow: false,
      currentSleepSeconds: 0,
      hasCapturedThisSession: false,
      jamKejadianTerakhir: timeStr,
      aktivitasTerakhir: 'Memperhatikan Materi',
      totalTidurMenitHariIni:
          student.totalTidurMenitHariIni + sessionMinutes,
      previousStatus: null,
    );

    _studentCache[studentId] = updated;
    _notifyListeners();
    await _syncStudentToFirebase(updated);
  }

  /// Akumulasi Total 1 Hari dan Penyimpanan ke Pelaporan
  /// Jika sudah lewat 1 hari, sistem mengakumulasi semua durasi tidur dan menyimpannya di pelaporan.
  Future<void> checkAndRollOverDailySleepReport() async {
    final today = _todayKey;
    final db = _db;

    for (var student in _studentCache.values) {
      if (student.lastReportDate != null && student.lastReportDate != today) {
        final yesterday = student.lastReportDate!;
        final totalSleepMinutes = student.totalTidurMenitHariIni;

        // Arsipkan pelaporan harian ke node Firebase
        if (db != null) {
          try {
            await db.ref('pelaporan_tidur_harian/${student.nim}/$yesterday').set({
              'nim': student.nim,
              'nama': student.nama,
              'tanggal': yesterday,
              'total_tidur_menit': totalSleepMinutes,
              'status_akhir': student.status,
              'diarsipkan_pada': DateTime.now().toIso8601String(),
            }).timeout(_timeout);
          } catch (e) {
            debugPrint('[PresensiService] Arsip pelaporan error: $e');
          }
        }

        // Reset akumulasi harian untuk hari baru
        final updated = student.copyWith(
          lastReportDate: today,
          accumulatedReportMinutes:
              student.accumulatedReportMinutes + totalSleepMinutes,
          totalTidurMenitHariIni: 0,
          currentSleepSeconds: 0,
          isSleepingNow: false,
        );
        _studentCache[student.nim] = updated;
        await _syncStudentToFirebase(updated);
      }
    }
    _notifyListeners();
  }

  // ===========================================================================
  // 6. SYNC KE FIREBASE REALTIME DATABASE
  // ===========================================================================
  Future<void> _syncStudentToFirebase(MahasiswaPresensi m) async {
    final db = _db;
    if (db == null) return;
    try {
      final ref = db.ref('presensi/$_todayKey/mahasiswa/${m.nim}');
      await ref.set(m.toJson()).timeout(_timeout);
    } catch (e) {
      debugPrint('[PresensiService] sync to Firebase failed: $e');
    }
  }

  Future<void> _saveHistoryItemToFirebase(
      String studentId, AttendanceHistoryItem item) async {
    final db = _db;
    if (db == null) return;
    try {
      final ref = db.ref('riwayat_presensi/$studentId/${item.id}');
      await ref.set(item.toJson()).timeout(_timeout);
    } catch (e) {
      debugPrint('[PresensiService] save history to Firebase failed: $e');
    }
  }

  // Mengambil riwayat lengkap mahasiswa langsung dari Firebase + merge cache lokal
  Future<List<AttendanceHistoryItem>> fetchStudentHistory(
      String studentId) async {
    final student = _studentCache[studentId];
    final Map<String, AttendanceHistoryItem> merged = {
      for (final h in (student?.riwayat ?? <AttendanceHistoryItem>[])) h.id: h,
    };

    final db = _db;
    if (db != null) {
      try {
        final snap = await db
            .ref('riwayat_presensi/$studentId')
            .get()
            .timeout(_timeout);
        if (snap.exists && snap.value is Map) {
          final map = snap.value as Map;
          for (final v in map.values) {
            if (v is Map) {
              final item = AttendanceHistoryItem.fromJson(
                Map<String, dynamic>.from(v),
              );
              merged[item.id] = item;
            }
          }
        }
      } catch (e) {
        debugPrint('[PresensiService] fetchHistory error: $e');
      }
    }

    final list = merged.values.toList()
      ..sort((a, b) => b.timestamp.compareTo(a.timestamp));
    return list;
  }
}
