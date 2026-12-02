import 'dart:async';
import 'dart:typed_data';
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import '../models/user_dosen.dart';
import '../models/iot_state.dart';
import '../models/mahasiswa.dart';
import '../services/api_service.dart';
import '../services/firebase_service.dart';
import '../services/presensi_service.dart';
import '../widgets/lecturer_avatar.dart';

// Posisi kotak deteksi di area frame. Koordinat asli belum ada di Firebase,
// jadi kotak ditempatkan pada slot tetap (maksimal 3 deteksi pertama).
class _BoxSlot {
  final double? left;
  final double? right;
  final double top;
  final double width;
  final double height;
  const _BoxSlot({
    this.left,
    this.right,
    required this.top,
    required this.width,
    required this.height,
  });
}

class MonitoringScreen extends StatefulWidget {
  final UserDosen dosen;
  const MonitoringScreen({super.key, required this.dosen});

  @override
  State<MonitoringScreen> createState() => _MonitoringScreenState();
}

class _MonitoringScreenState extends State<MonitoringScreen> {
  bool _isServerOnline = false;
  bool _isLoading = true;
  bool _isSwitchingCamera = false;
  int _feedReconnectEpoch = 0;
  IoTState? _iotState;
  List<MahasiswaPresensi> _presensiList = [];
  Timer? _timer;

  // [FIREBASE] data monitoring terbaru + langganan real-time
  Map<String, dynamic>? _monitoring;
  Map<String, dynamic>? _cameraStatus;
  StreamSubscription<Map<String, dynamic>?>? _monitoringSub;
  StreamSubscription<IoTState?>? _iotSub;
  StreamSubscription<List<MahasiswaPresensi>>? _presensiSub;

  static const List<_BoxSlot> _slots = [
    _BoxSlot(left: 40, top: 40, width: 95, height: 110),
    _BoxSlot(right: 50, top: 55, width: 105, height: 100),
    _BoxSlot(left: 150, top: 120, width: 90, height: 80),
  ];

  @override
  void initState() {
    super.initState();
    PresensiService().init();
    _presensiList = PresensiService().currentStudents;
    _refreshData();
    // Auto-refresh setiap 5 detik
    _timer = Timer.periodic(const Duration(seconds: 5), (_) => _refreshData());

    // [FIREBASE & PRESENSI SERVICE] real-time: satu sumber data yang sama dengan tab Presensi
    try {
      _monitoringSub = FirebaseService().watchLatest('monitoring').listen((
        data,
      ) {
        if (!mounted) return;
        setState(() => _monitoring = data);
      }, onError: (Object e) {});
      _iotSub = FirebaseService().watchIoT().listen((data) {
        if (!mounted || data == null) return;
        setState(() {
          _iotState = data;
          _isLoading = false;
        });
      }, onError: (Object e) {});
      _presensiSub = PresensiService().studentsStream.listen((data) {
        if (!mounted) return;
        setState(() {
          _presensiList = data;
          _isLoading = false;
        });
      }, onError: (Object e) {});
    } catch (_) {}
  }

  @override
  void dispose() {
    _timer?.cancel();
    _monitoringSub?.cancel();
    _iotSub?.cancel();
    _presensiSub?.cancel();
    super.dispose();
  }

  Future<void> _refreshData() async {
    final online = await ApiService().checkServerHealth();
    final iot = await ApiService().getIoTStatus();
    Map<String, dynamic>? camStatus;
    if (online) {
      camStatus = await ApiService().getCameraStatus();
      // Sinkronkan juga deteksi wajah real-time dari backend ke Firebase RTDB
      final rawPresensi = await ApiService().getPresensiBackendRaw();
      if (rawPresensi != null && rawPresensi['daftar_mahasiswa'] is List) {
        final list = (rawPresensi['daftar_mahasiswa'] as List)
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList();
        if (list.isNotEmpty) {
          await PresensiService().syncFromBackendCameraDetections(list);
        }
      }
    }
    final syncedPresensi = PresensiService().currentStudents;
    final presensi = syncedPresensi.isNotEmpty
        ? syncedPresensi
        : await ApiService().getPresensi();

    if (mounted) {
      setState(() {
        _isServerOnline = online;
        _iotState = iot;
        _presensiList = presensi;
        if (camStatus != null) _cameraStatus = camStatus;
        _isLoading = false;
      });
    }
  }

  Future<void> _switchCamera({int? cameraIndex, String? cameraSource}) async {
    if (_isSwitchingCamera) return;
    final messenger = ScaffoldMessenger.of(context);
    setState(() => _isSwitchingCamera = true);
    Map<String, dynamic> res = const {};
    try {
      res = await ApiService().startCamera(
        cameraIndex: cameraIndex,
        cameraSource: cameraSource,
      );
    } finally {
      if (mounted) {
        setState(() {
          _isSwitchingCamera = false;
          _feedReconnectEpoch++;
        });
      }
    }
    if (!mounted) return;
    final bool connected = res['camera_connected'] == true;
    messenger.hideCurrentSnackBar();
    messenger.showSnackBar(
      SnackBar(
        content: Text((res['pesan'] ?? 'Mengalihkan kamera...').toString()),
        backgroundColor:
            connected ? const Color(0xFF10B981) : const Color(0xFFF59E0B),
        behavior: SnackBarBehavior.floating,
        action: (!connected && cameraIndex != 0)
            ? SnackBarAction(
                label: 'Ke Internal (0)',
                textColor: Colors.white,
                onPressed: () => _switchCamera(cameraIndex: 0),
              )
            : null,
      ),
    );
    await _refreshData();
  }

  void _showIpCameraDialog() {
    final controller = TextEditingController();
    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Hubungkan IP Cam / DroidCam'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'Masukkan URL stream kamera eksternal (HTTP / RTSP):',
              style: TextStyle(fontSize: 13, color: Colors.grey),
            ),
            const SizedBox(height: 8),
            TextField(
              controller: controller,
              decoration: const InputDecoration(
                border: OutlineInputBorder(),
                hintText: 'http://192.168.1.10:4747/video',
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
              final url = controller.text.trim();
              Navigator.pop(ctx);
              if (url.isNotEmpty) {
                _switchCamera(cameraSource: url);
              }
            },
            child: const Text('Hubungkan'),
          ),
        ],
      ),
    );
  }

  // [FIREBASE] daftar deteksi dari monitoring/<sesi>/detail_deteksi
  List<Map<String, dynamic>> _deteksiList() {
    final raw = _monitoring?['detail_deteksi'];
    Iterable<dynamic> items = const [];
    if (raw is List) {
      items = raw;
    } else if (raw is Map) {
      items = raw.values;
    }
    return items
        .whereType<Map>()
        .map((e) => Map<String, dynamic>.from(e))
        .toList();
  }

  List<Widget> _buildDeteksiBoxes() {
    final list = _deteksiList();
    final widgets = <Widget>[];
    for (int i = 0; i < list.length && i < _slots.length; i++) {
      final d = list[i];
      final status = (d['status'] ?? '').toString().toLowerCase();
      final sleeping =
          (d['label'] ?? '').toString() == 'head_down' ||
          status.contains('tidur') ||
          status.contains('menunduk');
      final nama = (d['nama'] ?? '').toString();
      final conf = d['confidence'] is num
          ? (d['confidence'] as num).toStringAsFixed(2)
          : '-';
      final slot = _slots[i];
      widgets.add(
        Positioned(
          left: slot.left,
          right: slot.right,
          top: slot.top,
          child: _buildBoundingBox(
            label: '$nama (${sleeping ? 'Tertidur' : 'Fokus'})',
            confidence: conf,
            color: sleeping ? Colors.redAccent : Colors.greenAccent,
            width: slot.width,
            height: slot.height,
          ),
        ),
      );
    }
    return widgets;
  }

  @override
  Widget build(BuildContext context) {
    // Fokus & Tidur mengikuti deteksi kamera live; Hadir mengikuti rekap presensi hari ini
    final bool camConnected = _cameraStatus?['camera_connected'] == true;
    final int liveFokus = camConnected && _cameraStatus?['siswa_memperhatikan'] is num
        ? (_cameraStatus!['siswa_memperhatikan'] as num).toInt()
        : (_monitoring?['siswa_memperhatikan'] is num
            ? (_monitoring!['siswa_memperhatikan'] as num).toInt()
            : (_presensiList.where((m) => m.isHadir || m.isTerlambat).length));
    final int liveTidur = camConnected && _cameraStatus?['siswa_tertidur'] is num
        ? (_cameraStatus!['siswa_tertidur'] as num).toInt()
        : (_monitoring?['siswa_tertidur'] is num
            ? (_monitoring!['siswa_tertidur'] as num).toInt()
            : (_presensiList.where((m) => m.isTertidur).length));
    final int totalTerdaftar = _presensiList.length;
    final int siswaHadir = _presensiList.isNotEmpty
        ? _presensiList
            .where((m) => m.isHadir || m.isTerlambat || m.isTertidur)
            .length
        : (_cameraStatus?['siswa_hadir_hari_ini'] is num
            ? (_cameraStatus!['siswa_hadir_hari_ini'] as num).toInt()
            : (_monitoring?['siswa_hadir'] is num
                ? (_monitoring!['siswa_hadir'] as num).toInt()
                : 0));

    int siswaTidur = liveTidur;
    int siswaFokus = liveFokus;

    final bool aiOnline =
        _isServerOnline || (_monitoring?['server_online'] == true);
    final bool cudaActive = _cameraStatus?['cuda_active'] == true;
    final String resolusi = (_cameraStatus?['resolusi'] ?? _monitoring?['resolusi'] ?? '640x480').toString();
    final String fps = (_cameraStatus?['fps'] ?? _monitoring?['fps'] ?? '0').toString();
    final String camSource = (_cameraStatus?['source'] ?? 'LIVE CCTV POV').toString();
    final int? activeCamIdx = _cameraStatus?['camera_index'] is num
        ? (_cameraStatus!['camera_index'] as num).toInt()
        : null;

    return Scaffold(
      backgroundColor: const Color(0xFFF4F6F9),
      appBar: AppBar(
        leading: Padding(
          padding: const EdgeInsets.only(left: 12.0, top: 8.0, bottom: 8.0),
          child: LecturerAvatar(
            fotoUrl: ApiService().currentUser?.fotoUrl ?? widget.dosen.fotoUrl,
            nama: widget.dosen.nama,
            radius: 19,
            enableZoomOnTap: true,
            heroTag: 'home_header_lecturer_photo',
          ),
        ),
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              widget.dosen.mataKuliah,
              style: const TextStyle(
                fontSize: 16,
                fontWeight: FontWeight.bold,
                color: Color(0xFF1E293B),
              ),
            ),
            Text(
              '${widget.dosen.kelasAktif} • EduSense AI',
              style: const TextStyle(fontSize: 12, color: Color(0xFF64748B)),
            ),
          ],
        ),
        backgroundColor: Colors.white,
        elevation: 0.5,
        actions: [
          // Indikator Server Online / Offline
          Container(
            margin: const EdgeInsets.only(right: 16),
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
            decoration: BoxDecoration(
              color: aiOnline ? Colors.green.shade50 : Colors.orange.shade50,
              borderRadius: BorderRadius.circular(20),
              border: Border.all(
                color: aiOnline ? Colors.green : Colors.orange,
                width: 1,
              ),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                CircleAvatar(
                  radius: 4,
                  backgroundColor: aiOnline ? Colors.green : Colors.orange,
                ),
                const SizedBox(width: 6),
                Text(
                  aiOnline ? 'AI Online' : 'AI Offline',
                  style: TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w600,
                    color: aiOnline
                        ? Colors.green.shade800
                        : Colors.orange.shade800,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
      body: _isLoading
          ? const Center(child: CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _refreshData,
              child: SingleChildScrollView(
                physics: const AlwaysScrollableScrollPhysics(),
                padding: const EdgeInsets.all(16.0),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    // Alert Banner jika ada siswa tertidur
                    if (siswaTidur > 0)
                      Container(
                        margin: const EdgeInsets.only(bottom: 16),
                        padding: const EdgeInsets.all(14),
                        decoration: BoxDecoration(
                          gradient: LinearGradient(
                            colors: [Colors.red.shade600, Colors.red.shade700],
                          ),
                          borderRadius: BorderRadius.circular(14),
                          boxShadow: [
                            BoxShadow(
                              color: Colors.red.shade300.withValues(alpha: 0.5),
                              blurRadius: 10,
                              offset: const Offset(0, 4),
                            ),
                          ],
                        ),
                        child: Row(
                          children: [
                            const Icon(
                              Icons.warning_amber_rounded,
                              color: Colors.white,
                              size: 28,
                            ),
                            const SizedBox(width: 12),
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  const Text(
                                    'Peringatan Perhatian Kelas!',
                                    style: TextStyle(
                                      color: Colors.white,
                                      fontWeight: FontWeight.bold,
                                      fontSize: 14,
                                    ),
                                  ),
                                  Text(
                                    '$siswaTidur mahasiswa terdeteksi menunduk / tertidur saat sesi materi.',
                                    style: TextStyle(
                                      color: Colors.white.withValues(
                                        alpha: 0.9,
                                      ),
                                      fontSize: 12,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ],
                        ),
                      ),

                    // CCTV Live Stream Feed Simulation
                    Container(
                      width: double.infinity,
                      decoration: BoxDecoration(
                        color: Colors.black,
                        borderRadius: BorderRadius.circular(16),
                        boxShadow: [
                          BoxShadow(
                            color: Colors.black.withValues(alpha: 0.15),
                            blurRadius: 12,
                            offset: const Offset(0, 6),
                          ),
                        ],
                      ),
                      clipBehavior: Clip.antiAlias,
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          // Header Stream
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 14,
                              vertical: 8,
                            ),
                            color: const Color(0xFF1E293B),
                            child: Row(
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              children: [
                                Row(
                                  children: [
                                    CircleAvatar(
                                      radius: 4,
                                      backgroundColor: camConnected ? Colors.greenAccent : Colors.red,
                                    ),
                                    const SizedBox(width: 6),
                                    Text(
                                      camConnected ? 'LIVE $camSource' : 'LIVE CCTV POV',
                                      style: const TextStyle(
                                        color: Colors.white,
                                        fontSize: 11,
                                        fontWeight: FontWeight.bold,
                                      ),
                                    ),
                                    if (cudaActive) ...[
                                      const SizedBox(width: 6),
                                      Container(
                                        padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 1),
                                        decoration: BoxDecoration(
                                          color: Colors.green.withValues(alpha: 0.25),
                                          borderRadius: BorderRadius.circular(4),
                                        ),
                                        child: const Text(
                                          'CUDA',
                                          style: TextStyle(
                                            color: Colors.greenAccent,
                                            fontSize: 9.5,
                                            fontWeight: FontWeight.bold,
                                          ),
                                        ),
                                      ),
                                    ],
                                  ],
                                ),
                                PopupMenuButton<int>(
                                  tooltip: 'Pilih Sumber Kamera',
                                  enabled: !_isSwitchingCamera,
                                  onSelected: (idx) {
                                    if (idx == -2) {
                                      _showIpCameraDialog();
                                    } else if (idx == -1) {
                                      _switchCamera();
                                    } else {
                                      _switchCamera(cameraIndex: idx);
                                    }
                                  },
                                  itemBuilder: (_) => [
                                    PopupMenuItem(
                                      value: 0,
                                      child: Text(
                                        '${camConnected && activeCamIdx == 0 ? '✓ ' : ''}Webcam Laptop / Internal (Index 0)',
                                      ),
                                    ),
                                    PopupMenuItem(
                                      value: 1,
                                      child: Text(
                                        '${camConnected && activeCamIdx == 1 ? '✓ ' : ''}Webcam Eksternal (Index 1)',
                                      ),
                                    ),
                                    PopupMenuItem(
                                      value: 2,
                                      child: Text(
                                        '${camConnected && activeCamIdx == 2 ? '✓ ' : ''}Webcam Eksternal (Index 2)',
                                      ),
                                    ),
                                    PopupMenuItem(
                                      value: 3,
                                      child: Text(
                                        '${camConnected && activeCamIdx == 3 ? '✓ ' : ''}Webcam USB Lain (Index 3)',
                                      ),
                                    ),
                                    const PopupMenuItem(
                                      value: -1,
                                      child: Text('Auto Detect Kamera'),
                                    ),
                                    const PopupMenuItem(
                                      value: -2,
                                      child: Text('URL IP Cam / DroidCam...'),
                                    ),
                                  ],
                                  child: Row(
                                    mainAxisSize: MainAxisSize.min,
                                    children: [
                                      if (_isSwitchingCamera) ...[
                                        const SizedBox(
                                          width: 12,
                                          height: 12,
                                          child: CircularProgressIndicator(
                                            strokeWidth: 1.8,
                                            color: Colors.white70,
                                          ),
                                        ),
                                        const SizedBox(width: 6),
                                        const Text(
                                          'Mengalihkan...',
                                          style: TextStyle(
                                            color: Colors.white70,
                                            fontSize: 10.5,
                                          ),
                                        ),
                                      ] else ...[
                                        const Icon(
                                          Icons.cameraswitch_rounded,
                                          color: Colors.white70,
                                          size: 15,
                                        ),
                                        const SizedBox(width: 4),
                                        const Text(
                                          'Ganti Cam',
                                          style: TextStyle(
                                            color: Colors.white70,
                                            fontSize: 10.5,
                                          ),
                                        ),
                                      ],
                                    ],
                                  ),
                                ),
                              ],
                            ),
                          ),

                          // Area Frame Gambar Kamera dengan Bounding Boxes
                          Stack(
                            children: [
                              _LiveCctvFeed(
                                isOnline: aiOnline,
                                kelas: widget.dosen.kelasAktif,
                                reconnectEpoch: _feedReconnectEpoch,
                                onReconnect: () => _switchCamera(),
                              ),

                              // [FIREBASE] Overlay Bounding Box jika data berasal dari riwayat Firebase
                              if (!aiOnline) ..._buildDeteksiBoxes(),
                            ],
                          ),

                          // Stream Bottom bar
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 12,
                              vertical: 8,
                            ),
                            color: const Color(0xFF1E293B),
                            child: Row(
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              children: [
                                Text(
                                  'Resolusi: $resolusi @ ${fps}fps',
                                  style: const TextStyle(
                                    color: Colors.white70,
                                    fontSize: 11,
                                  ),
                                ),
                                TextButton.icon(
                                  style: TextButton.styleFrom(
                                    padding: EdgeInsets.zero,
                                    minimumSize: const Size(50, 24),
                                    tapTargetSize:
                                        MaterialTapTargetSize.shrinkWrap,
                                  ),
                                  onPressed: () async {
                                    final messenger = ScaffoldMessenger.of(context);
                                    messenger.showSnackBar(
                                      const SnackBar(
                                        content: Text(
                                          'Memindai wajah & deteksi tidur dari kamera live...',
                                        ),
                                        duration: Duration(seconds: 1),
                                      ),
                                    );
                                    final res = await ApiService().scanPresensiKamera();
                                    if (!mounted) return;
                                    if (res['status'] == 'success' && res['mahasiswa'] is Map) {
                                      await PresensiService().syncFromBackendCameraDetections([
                                        Map<String, dynamic>.from(res['mahasiswa'] as Map),
                                      ]);
                                    }
                                    messenger.showSnackBar(
                                      SnackBar(
                                        content: Text(
                                          (res['pesan'] ?? 'Pemindaian live cam selesai.').toString(),
                                        ),
                                        backgroundColor: res['status'] == 'success'
                                            ? const Color(0xFF10B981)
                                            : const Color(0xFFF59E0B),
                                        behavior: SnackBarBehavior.floating,
                                      ),
                                    );
                                    await _refreshData();
                                  },
                                  icon: const Icon(
                                    Icons.face_retouching_natural_rounded,
                                    size: 14,
                                    color: Colors.blueAccent,
                                  ),
                                  label: const Text(
                                    'Pindai Live Cam',
                                    style: TextStyle(
                                      color: Colors.blueAccent,
                                      fontSize: 11,
                                    ),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ],
                      ),
                    ),

                    const SizedBox(height: 20),

                    // Ringkasan Statistik Siswa
                    const Text(
                      'Statistik Perhatian Siswa',
                      style: TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.bold,
                        color: Color(0xFF1E293B),
                      ),
                    ),
                    const SizedBox(height: 12),

                    Row(
                      children: [
                        Expanded(
                          child: _buildMetricCard(
                            title: 'Hadir di Kelas',
                            value: totalTerdaftar > 0
                                ? '$siswaHadir/$totalTerdaftar'
                                : '$siswaHadir',
                            icon: Icons.people_alt_outlined,
                            color: const Color(0xFF1E3A8A),
                          ),
                        ),
                        const SizedBox(width: 12),
                        Expanded(
                          child: _buildMetricCard(
                            title: 'Memperhatikan',
                            value: '$siswaFokus',
                            icon: Icons.visibility_outlined,
                            color: Colors.green.shade600,
                          ),
                        ),
                        const SizedBox(width: 12),
                        Expanded(
                          child: _buildMetricCard(
                            title: 'Tertidur',
                            value: '$siswaTidur',
                            icon: Icons.hotel_outlined,
                            color: Colors.red.shade600,
                          ),
                        ),
                      ],
                    ),

                    const SizedBox(height: 20),

                    // Kartu Kondisi IoT Kelas
                    const Text(
                      'Telemetri Lingkungan Kelas (IoT)',
                      style: TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.bold,
                        color: Color(0xFF1E293B),
                      ),
                    ),
                    const SizedBox(height: 12),

                    Container(
                      padding: const EdgeInsets.all(16),
                      decoration: BoxDecoration(
                        color: Colors.white,
                        borderRadius: BorderRadius.circular(16),
                        boxShadow: [
                          BoxShadow(
                            color: Colors.black.withValues(alpha: 0.04),
                            blurRadius: 10,
                            offset: const Offset(0, 4),
                          ),
                        ],
                      ),
                      child: Row(
                        children: [
                          Container(
                            padding: const EdgeInsets.all(12),
                            decoration: BoxDecoration(
                              color: Colors.orange.shade50,
                              borderRadius: BorderRadius.circular(12),
                            ),
                            child: const Icon(
                              Icons.thermostat_outlined,
                              color: Colors.orange,
                              size: 32,
                            ),
                          ),
                          const SizedBox(width: 14),
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  'Suhu: ${_iotState?.suhu ?? 28.5}°C • Kelembaban: ${_iotState?.kelembaban ?? 65}%',
                                  style: const TextStyle(
                                    fontWeight: FontWeight.bold,
                                    fontSize: 14,
                                    color: Color(0xFF1E293B),
                                  ),
                                ),
                                const SizedBox(height: 4),
                                Text(
                                  'Mode Kipas: ${_iotState?.modeKipas ?? 'Auto'} (Kecepatan ${_iotState?.kecepatanKipas ?? 2})',
                                  style: const TextStyle(
                                    fontSize: 12,
                                    color: Color(0xFF64748B),
                                  ),
                                ),
                              ],
                            ),
                          ),
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 10,
                              vertical: 6,
                            ),
                            decoration: BoxDecoration(
                              color: Colors.blue.shade50,
                              borderRadius: BorderRadius.circular(8),
                            ),
                            child: Text(
                              _iotState?.statusRuangan ?? 'Normal',
                              style: TextStyle(
                                fontSize: 11,
                                fontWeight: FontWeight.bold,
                                color: Colors.blue.shade800,
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
            ),
    );
  }

  Widget _buildBoundingBox({
    required String label,
    required String confidence,
    required Color color,
    required double width,
    required double height,
  }) {
    return Container(
      width: width,
      height: height,
      decoration: BoxDecoration(
        border: Border.all(color: color, width: 2),
        borderRadius: BorderRadius.circular(4),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
            color: color,
            child: Text(
              '$label $confidence',
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(
                color: Colors.black,
                fontSize: 8.5,
                fontWeight: FontWeight.bold,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildMetricCard({
    required String title,
    required String value,
    required IconData icon,
    required Color color,
  }) {
    return Container(
      padding: const EdgeInsets.all(14),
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
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, color: color, size: 24),
          const SizedBox(height: 10),
          Text(
            value,
            style: TextStyle(
              fontSize: 22,
              fontWeight: FontWeight.bold,
              color: color,
            ),
          ),
          const SizedBox(height: 4),
          Text(
            title,
            style: const TextStyle(fontSize: 11, color: Color(0xFF64748B)),
          ),
        ],
      ),
    );
  }
}

/// Widget Live Video Streaming Feed dari Kamera Laptop / CCTV Server
class _LiveCctvFeed extends StatefulWidget {
  final bool isOnline;
  final String kelas;
  final int reconnectEpoch;
  final Future<void> Function()? onReconnect;
  const _LiveCctvFeed({
    required this.isOnline,
    required this.kelas,
    this.reconnectEpoch = 0,
    this.onReconnect,
  });

  @override
  State<_LiveCctvFeed> createState() => _LiveCctvFeedState();
}

class _LiveCctvFeedState extends State<_LiveCctvFeed> {
  final http.Client _httpClient = http.Client();
  Uint8List? _latestFrame;
  bool _hasFeedError = false;
  String? _feedErrorMessage;
  bool _isPolling = false;

  @override
  void initState() {
    super.initState();
    _startStreamPolling();
  }

  void _startStreamPolling() {
    if (_isPolling || !widget.isOnline || _hasFeedError) return;
    _isPolling = true;
    unawaited(_pollFrames());
  }

  Future<void> _pollFrames() async {
    try {
      int consecutiveErrors = 0;
      while (mounted && widget.isOnline && !_hasFeedError) {
        try {
          final frameUri = Uri.parse(
            ApiService().getCameraFrameUrl(),
          );
          final response = await _httpClient
              .get(
                frameUri,
                headers: {
                  ...ApiService().authHeaders,
                  'ngrok-skip-browser-warning': 'true',
                },
              )
              .timeout(const Duration(seconds: 4));

          if (response.statusCode == 200 &&
              response.headers['content-type']?.startsWith('image/') == true) {
            consecutiveErrors = 0;
            if (!mounted) return;
            setState(() => _latestFrame = response.bodyBytes);
          } else {
            consecutiveErrors++;
          }
        } catch (_) {
          consecutiveErrors++;
        }

        if (consecutiveErrors >= 12) {
          if (mounted) {
            setState(() {
              _hasFeedError = true;
              _feedErrorMessage =
                  'Menunggu stream kamera dari ${ApiService().baseUrl}...';
            });
          }
          // Auto-retry perlahan setiap 2 detik agar langsung tersambung begitu server menyala
          await Future<void>.delayed(const Duration(seconds: 2));
          if (!mounted || !widget.isOnline) break;
          consecutiveErrors = 0;
          setState(() => _hasFeedError = false);
          continue;
        }

        await Future<void>.delayed(
          Duration(milliseconds: consecutiveErrors > 0 ? 450 : 75),
        );
      }
    } catch (error) {
      if (mounted) {
        setState(() {
          _hasFeedError = true;
          _feedErrorMessage = error.toString();
        });
      }
    } finally {
      _isPolling = false;
    }
  }

  @override
  void didUpdateWidget(covariant _LiveCctvFeed oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.isOnline != oldWidget.isOnline) {
      if (widget.isOnline) {
        _hasFeedError = false;
        _feedErrorMessage = null;
        _latestFrame = null;
        _startStreamPolling();
      }
    } else if (widget.reconnectEpoch != oldWidget.reconnectEpoch &&
        widget.isOnline) {
      _hasFeedError = false;
      _feedErrorMessage = null;
      _startStreamPolling();
    }
  }

  @override
  void dispose() {
    _httpClient.close();
    super.dispose();
  }

  void _showServerDialog(BuildContext context) {
    final controller = TextEditingController(text: ApiService().baseUrl);
    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Ubah Alamat Server CCTV'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'Masukkan URL Server (Cloudflare atau IP Lokal):',
              style: TextStyle(fontSize: 13, color: Colors.grey),
            ),
            const SizedBox(height: 8),
            TextField(
              controller: controller,
              decoration: const InputDecoration(
                border: OutlineInputBorder(),
                hintText: 'https://xxx.trycloudflare.com',
              ),
            ),
            const SizedBox(height: 10),
            const Text(
              'Catatan: Gunakan URL Cloudflare Tunnel agar bisa diakses dari jaringan internet mana saja.',
              style: TextStyle(fontSize: 11, color: Colors.blueGrey),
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
              ApiService().updateBaseUrl(controller.text);
              Navigator.pop(ctx);
              setState(() {});
            },
            child: const Text('Simpan'),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (!widget.isOnline || _hasFeedError || _latestFrame == null) {
      final isLoading =
          widget.isOnline && !_hasFeedError && _latestFrame == null;
      return InkWell(
        onTap: _hasFeedError ? () => _showServerDialog(context) : null,
        child: Container(
          height: 210,
          width: double.infinity,
          color: const Color(0xFF0F172A),
          child: Center(
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                if (isLoading)
                  const SizedBox(
                    width: 24,
                    height: 24,
                    child: CircularProgressIndicator(
                      strokeWidth: 2,
                      color: Colors.blueAccent,
                    ),
                  )
                else
                  Icon(
                    widget.isOnline
                        ? Icons.videocam_off_outlined
                        : Icons.wifi_off_rounded,
                    size: 44,
                    color: Colors.white.withValues(alpha: 0.35),
                  ),
                const SizedBox(height: 8),
                Text(
                  isLoading
                      ? 'Menghubungkan Stream Kamera CCTV...'
                      : widget.isOnline
                      ? 'Kamera Belum Aktif di Server'
                      : 'Server CCTV Belum Terhubung',
                  style: TextStyle(
                    color: Colors.white.withValues(alpha: 0.85),
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                if (_feedErrorMessage != null) ...[
                  const SizedBox(height: 4),
                  Text(
                    _feedErrorMessage!,
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      color: Colors.white.withValues(alpha: 0.5),
                      fontSize: 10,
                    ),
                  ),
                ],
                const SizedBox(height: 4),
                Text(
                  'Alamat: ${ApiService().baseUrl}',
                  style: TextStyle(
                    color: Colors.white.withValues(alpha: 0.5),
                    fontSize: 11,
                  ),
                ),
                if (_hasFeedError) ...[
                  const SizedBox(height: 8),
                  ElevatedButton.icon(
                    style: ElevatedButton.styleFrom(
                      backgroundColor: const Color(0xFF1E293B),
                      padding: const EdgeInsets.symmetric(
                        horizontal: 12,
                        vertical: 6,
                      ),
                    ),
                    onPressed: () async {
                      if (widget.onReconnect != null) {
                        await widget.onReconnect!();
                      }
                      if (!mounted) return;
                      setState(() {
                        _hasFeedError = false;
                        _feedErrorMessage = null;
                      });
                      _startStreamPolling();
                    },
                    icon: const Icon(
                      Icons.refresh,
                      size: 14,
                      color: Colors.blueAccent,
                    ),
                    label: const Text(
                      'Hubungkan Ulang',
                      style: TextStyle(fontSize: 11, color: Colors.blueAccent),
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      );
    }

    return Image.memory(
      _latestFrame!,
      height: 210,
      width: double.infinity,
      fit: BoxFit.cover,
      gaplessPlayback: true,
    );
  }
}
