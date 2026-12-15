# Sistem Pelaporan Maintenance Asrama SCWE

Aplikasi Flask untuk membuat laporan kerusakan fasilitas dan melihat riwayat penanganan maintenance. Data laporan, kategori, jenis kerusakan, dan perubahan status disimpan di MySQL.

## Struktur folder

```text
.
├── app.py
├── requirements.txt
├── README.md
├── database/
│   ├── schema.sql          # Database, tabel, relasi, dan data contoh
│   ├── queries.sql         # Query laporan dan riwayat maintenance
│   └── migration_users.sql # Migrasi untuk database versi sebelumnya
├── static/
│   ├── css/style.css
│   └── js/app.js
├── templates/
│   ├── index.html
│   └── login.html
└── tests/
    └── test_app.py
```

## 1. Siapkan database MySQL

Pastikan MySQL Server aktif.

- **Instalasi baru:** jalankan `database/schema.sql` melalui MySQL Workbench atau terminal MySQL. Script tersebut membuat database `scwe_maintenance`, tabel relasional, kategori/jenis kerusakan, laporan contoh, serta akun awal.
- **Database dari versi aplikasi sebelumnya:** jalankan `database/migration_users.sql` satu kali untuk menambahkan tabel akun dan relasi pemilik laporan tanpa menghapus laporan yang sudah tersimpan.

Contoh dari Command Prompt Windows:

```bat
mysql -u root -p < database\schema.sql
```

Untuk database lama, jalankan migrasi satu kali:

```bat
mysql -u root -p < database\migration_users.sql
```

Query untuk melihat laporan dan riwayat pekerjaan tersedia di `database/queries.sql`. Contoh query riwayat maintenance selesai:

```sql
SELECT r.ticket_code, r.reporter, c.name AS category, d.name AS damage_type,
       r.building, r.floor, r.room, r.reported_at,
       MAX(u.created_at) AS completed_at
FROM reports AS r
JOIN categories AS c ON c.id = r.category_id
JOIN damage_types AS d ON d.id = r.damage_type_id
LEFT JOIN report_updates AS u
  ON u.report_id = r.id AND u.title = 'Selesai diperbaiki'
WHERE r.status = 'Selesai'
GROUP BY r.id, r.ticket_code, r.reporter, c.name, d.name,
         r.building, r.floor, r.room, r.reported_at
ORDER BY completed_at DESC;
```

## 2. Konfigurasi dan jalankan Flask

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

$env:MYSQL_HOST = "127.0.0.1"
$env:MYSQL_PORT = "3306"
$env:MYSQL_USER = "root"
$env:MYSQL_PASSWORD = "password-mysql-anda"
$env:MYSQL_DATABASE = "scwe_maintenance"
$env:FLASK_SECRET_KEY = "ganti-dengan-secret-random"
$env:FLASK_PORT = "5001"

python app.py
```

Buka `http://127.0.0.1:5001`. Port default aplikasi adalah `5001` karena port `5000` dapat dipakai layanan Windows. Port dapat diubah lewat variabel `FLASK_PORT`.

Akun awal tersimpan di tabel `users`:

| Role | Username | Password |
|---|---|---|
| Penghuni | `user` | `user123` |
| Admin / Petugas | `admin` | `admin123` |

Password disimpan dalam bentuk hash. Login memeriksa akun dan role dari MySQL; role tidak bisa diganti hanya dengan tombol di halaman.
Lokasi pada form laporan dibatasi ke **Gedung 1** atau **Gedung 2**, dengan lantai **1–10**.

## Penyimpanan data

- Laporan disimpan di tabel `reports`.
- Riwayat perubahan status dicatat per entri di `report_updates`.
- Kategori dan pilihan kerusakan dikelola di `categories` dan `damage_types`.
- Akun dan role tersimpan di tabel `users`; laporan baru ditautkan ke akun pelapor.
- Foreign key mencegah penghapusan kategori atau jenis kerusakan yang masih dipakai laporan.
- Query CRUD di Flask menggunakan parameter SQL untuk mencegah penyusunan query dari input pengguna.

Ganti password akun awal dan secret aplikasi sebelum dipakai di lingkungan produksi.

Jalankan pengujian: `python -m unittest discover -s tests`.
