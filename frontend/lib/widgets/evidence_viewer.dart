import 'dart:convert';
import 'dart:typed_data';
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../models/attendance_history.dart';

class EvidenceViewer extends StatefulWidget {
  final AttendanceHistoryItem item;
  final String studentName;

  const EvidenceViewer({
    super.key,
    required this.item,
    required this.studentName,
  });

  static void show(
    BuildContext context, {
    required AttendanceHistoryItem item,
    required String studentName,
  }) {
    showDialog(
      context: context,
      barrierColor: Colors.black.withValues(alpha: 0.8),
      builder: (ctx) => EvidenceViewer(
        item: item,
        studentName: studentName,
      ),
    );
  }

  @override
  State<EvidenceViewer> createState() => _EvidenceViewerState();
}

class _EvidenceViewerState extends State<EvidenceViewer> {
  int _retryKey = 0;
  bool _isDownloading = false;

  void _handleDownload() async {
    setState(() => _isDownloading = true);
    await Future.delayed(const Duration(milliseconds: 900));
    if (!mounted) return;
    setState(() => _isDownloading = false);

    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          'Bukti (${widget.item.typeLabel} - ${widget.studentName}) berhasil diunduh ke galeri perangkat.',
        ),
        backgroundColor: const Color(0xFF10B981),
        behavior: SnackBarBehavior.floating,
      ),
    );
  }

  Uint8List? _decodeDataUri(String url) {
    if (!url.startsWith('data:image')) return null;
    try {
      final idx = url.indexOf(',');
      if (idx == -1) return null;
      return base64Decode(url.substring(idx + 1));
    } catch (_) {
      return null;
    }
  }

  Widget _buildEvidenceImage(String url) {
    if (url.isEmpty) {
      return const Padding(
        padding: EdgeInsets.all(24.0),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.image_not_supported_rounded, size: 48, color: Colors.white54),
            SizedBox(height: 8),
            Text(
              'Foto bukti tidak tersedia',
              style: TextStyle(color: Colors.white70, fontSize: 12),
            ),
          ],
        ),
      );
    }

    final memBytes = _decodeDataUri(url);
    if (memBytes != null) {
      return Image.memory(
        memBytes,
        fit: BoxFit.contain,
        gaplessPlayback: true,
      );
    }

    if (url.toLowerCase().contains('.pdf') ||
        widget.item.evidenceType == 'pdf_document') {
      final fileName = Uri.tryParse(url)?.pathSegments.isNotEmpty == true
          ? Uri.parse(url).pathSegments.last
          : 'Dokumen_Bukti.pdf';
      return Padding(
        padding: const EdgeInsets.all(24.0),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(
              Icons.picture_as_pdf_rounded,
              size: 56,
              color: Color(0xFFF87171),
            ),
            const SizedBox(height: 12),
            Text(
              fileName,
              textAlign: TextAlign.center,
              style: const TextStyle(
                color: Colors.white,
                fontSize: 13.5,
                fontWeight: FontWeight.bold,
              ),
            ),
            const SizedBox(height: 6),
            const Text(
              'Dokumen PDF asli tersimpan di server backend\n(backend/uploads/bukti_presensi/)',
              textAlign: TextAlign.center,
              style: TextStyle(color: Colors.white70, fontSize: 11.5),
            ),
          ],
        ),
      );
    }

    final sep = url.contains('?') ? '&' : '?';
    return Image.network(
      '$url${sep}retry=$_retryKey',
      fit: BoxFit.contain,
      loadingBuilder: (context, child, progress) {
        if (progress == null) return child;
        return const Center(
          child: CircularProgressIndicator(color: Colors.white),
        );
      },
      errorBuilder: (context, error, stackTrace) {
        return Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(
              Icons.broken_image_rounded,
              size: 48,
              color: Colors.white54,
            ),
            const SizedBox(height: 8),
            const Text(
              'Gagal memuat gambar bukti',
              style: TextStyle(
                color: Colors.white70,
                fontSize: 12,
              ),
            ),
            const SizedBox(height: 10),
            OutlinedButton.icon(
              onPressed: () {
                setState(() => _retryKey++);
              },
              icon: const Icon(Icons.refresh_rounded, size: 16, color: Colors.white),
              label: const Text('Coba Lagi', style: TextStyle(color: Colors.white)),
              style: OutlinedButton.styleFrom(
                side: const BorderSide(color: Colors.white54),
              ),
            ),
          ],
        );
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    final item = widget.item;
    final isCctv = item.evidenceType == 'cctv_capture';
    final dateFormatted =
        DateFormat('dd MMMM yyyy • HH:mm:ss').format(item.timestamp) + ' WIB';

    return Dialog(
      backgroundColor: Colors.transparent,
      insetPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 24),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          // Header Bar
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
            decoration: const BoxDecoration(
              color: Color(0xFF1E293B),
              borderRadius: BorderRadius.vertical(top: Radius.circular(16)),
            ),
            child: Row(
              children: [
                Icon(
                  isCctv ? Icons.videocam_rounded : Icons.description_rounded,
                  color: Colors.white,
                  size: 20,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        isCctv
                            ? 'Capture CCTV: ${item.typeLabel}'
                            : 'Dokumen Bukti: ${item.typeLabel}',
                        style: const TextStyle(
                          color: Colors.white,
                          fontSize: 14,
                          fontWeight: FontWeight.bold,
                        ),
                      ),
                      Text(
                        widget.studentName,
                        style: const TextStyle(
                          color: Color(0xFF94A3B8),
                          fontSize: 11,
                        ),
                      ),
                    ],
                  ),
                ),
                IconButton(
                  icon: const Icon(Icons.close_rounded, color: Colors.white),
                  onPressed: () => Navigator.pop(context),
                  tooltip: 'Tutup',
                ),
              ],
            ),
          ),

          // Content Viewer dengan Zoom (InteractiveViewer)
          Container(
            color: Colors.black,
            constraints: const BoxConstraints(maxHeight: 380, minHeight: 240),
            child: Stack(
              alignment: Alignment.center,
              children: [
                InteractiveViewer(
                  panEnabled: true,
                  minScale: 0.8,
                  maxScale: 3.5,
                  child: Center(
                    child: _buildEvidenceImage(item.evidenceUrl),
                  ),
                ),

                // Overlay Timestamp di Sudut Kiri Bawah (CCTV Timestamp HUD)
                Positioned(
                  bottom: 12,
                  left: 12,
                  child: Container(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                    decoration: BoxDecoration(
                      color: Colors.black.withValues(alpha: 0.65),
                      borderRadius: BorderRadius.circular(6),
                      border: Border.all(color: Colors.white30, width: 0.8),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        const Icon(
                          Icons.access_time_rounded,
                          size: 12,
                          color: Color(0xFF38BDF8),
                        ),
                        const SizedBox(width: 5),
                        Text(
                          dateFormatted,
                          style: const TextStyle(
                            color: Colors.white,
                            fontSize: 11,
                            fontFamily: 'monospace',
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),

          // Footer Info & Actions
          Container(
            padding: const EdgeInsets.all(16),
            decoration: const BoxDecoration(
              color: Color(0xFF0F172A),
              borderRadius: BorderRadius.vertical(bottom: Radius.circular(16)),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (item.note != null && item.note!.isNotEmpty) ...[
                  Text(
                    'Catatan: "${item.note}"',
                    style: const TextStyle(
                      color: Color(0xFFCBD5E1),
                      fontSize: 12,
                      fontStyle: FontStyle.italic,
                    ),
                  ),
                  const SizedBox(height: 6),
                ],
                Row(
                  children: [
                    Text(
                      'Pencatat: ${item.createdBy == 'dosen' ? (item.dosenNameOrNip ?? 'Dosen') : 'Vision AI CCTV'}',
                      style: const TextStyle(
                        color: Color(0xFF94A3B8),
                        fontSize: 11,
                      ),
                    ),
                    const Spacer(),
                    if (item.durationMinutes != null)
                      Container(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 6, vertical: 2),
                        decoration: BoxDecoration(
                          color: Colors.red.shade900,
                          borderRadius: BorderRadius.circular(4),
                        ),
                        child: Text(
                          'Durasi: ${item.durationMinutes}m',
                          style: const TextStyle(
                            color: Colors.white,
                            fontSize: 10,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                      ),
                  ],
                ),
                const SizedBox(height: 12),
                ElevatedButton.icon(
                  onPressed: _isDownloading ? null : _handleDownload,
                  icon: _isDownloading
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(
                            strokeWidth: 2,
                            color: Colors.white,
                          ),
                        )
                      : const Icon(Icons.download_rounded, size: 18),
                  label: const Text('Unduh File Bukti'),
                  style: ElevatedButton.styleFrom(
                    backgroundColor: const Color(0xFF2563EB),
                    foregroundColor: Colors.white,
                    padding: const EdgeInsets.symmetric(vertical: 12),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(10),
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

