class IoTState {
  final double suhu;
  final double kelembaban;
  final String modeKipas;
  final int kecepatanKipas;
  final String statusRuangan;

  IoTState({
    required this.suhu,
    required this.kelembaban,
    required this.modeKipas,
    required this.kecepatanKipas,
    required this.statusRuangan,
  });

  factory IoTState.fromJson(Map<String, dynamic> json) {
    double parseNum(dynamic val, double fallback) {
      if (val is num) return val.toDouble();
      if (val is String) {
        final parsed = double.tryParse(val);
        if (parsed != null) return parsed;
      }
      return fallback;
    }

    int parseInt(dynamic val, int fallback) {
      if (val is int) return val;
      if (val is num) return val.toInt();
      if (val is String) {
        final parsed = int.tryParse(val);
        if (parsed != null) return parsed;
      }
      return fallback;
    }

    return IoTState(
      suhu: parseNum(json['suhu'], 28.0),
      kelembaban: parseNum(json['kelembaban'], 60.0),
      modeKipas: (json['mode_kipas'] ?? 'Auto').toString(),
      kecepatanKipas: parseInt(json['kecepatan_kipas'], 1),
      statusRuangan: (json['status_ruangan'] ?? 'Normal').toString(),
    );
  }

  IoTState copyWith({
    double? suhu,
    double? kelembaban,
    String? modeKipas,
    int? kecepatanKipas,
    String? statusRuangan,
  }) {
    return IoTState(
      suhu: suhu ?? this.suhu,
      kelembaban: kelembaban ?? this.kelembaban,
      modeKipas: modeKipas ?? this.modeKipas,
      kecepatanKipas: kecepatanKipas ?? this.kecepatanKipas,
      statusRuangan: statusRuangan ?? this.statusRuangan,
    );
  }
}
