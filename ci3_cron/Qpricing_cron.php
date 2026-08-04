<?php
/**
 * Q-Pricing Cron Controller
 *
 * CodeIgniter 3 uyumlu — her saat başı çalıştırılır.
 * Q-Pricing API'sine istek atar, onay bekleyen kayıt varsa
 * WhatsApp grubuna bildirim gönderilmesini tetikler.
 *
 * Kullanım:
 *   1. Bu dosyayı application/controllers/ dizinine kopyala
 *   2. application/config/config.php içinde:
 *        $config['base_url'] = 'http://192.168.1.66/';
 *      veya controller içindeki API_URL'i doğrudan güncelle
 *   3. Sunucuda crontab -e ile saat başı çalıştır:
 *        0 * * * * php /path/to/index.php Qpricing_cron notify_pending
 *
 *   Alternatif (wget ile):
 *        0 * * * * wget -q -O /dev/null "http://192.168.1.66/index.php/Qpricing_cron/notify_pending"
 *
 *   Alternatif (curl ile):
 *        0 * * * * curl -s "http://192.168.1.66/index.php/Qpricing_cron/notify_pending" > /dev/null
 */

defined('BASEPATH') OR exit('No direct script access allowed');

class Qpricing_cron extends CI_Controller
{
    /**
     * Q-Pricing FastAPI sunucu adresi.
     * CI config'den okumak istersen $this->config->item('qpricing_api_url') kullan.
     */
    private string $api_base_url = 'http://192.168.1.205:8000';

    public function __construct()
    {
        parent::__construct();
        // Sadece CLI veya belirli IP'lerden erişime izin ver
        if (! $this->input->is_cli_request()) {
            $allowed_ips = ['127.0.0.1', '::1', '192.168.1.66'];
            if (! in_array($this->input->ip_address(), $allowed_ips, true)) {
                show_error('Bu controller yalnızca CLI veya yerel ağdan erişilebilir.', 403);
            }
        }
    }

    /**
     * notify_pending
     *
     * Q-Pricing cron API'sini çağırır.
     * Crontab: 0 * * * * php /path/to/index.php Qpricing_cron notify_pending
     */
    public function notify_pending(): void
    {
        $url = rtrim($this->api_base_url, '/') . '/api/v1/cron/notify-pending-review';

        $ch = curl_init();
        curl_setopt_array($ch, [
            CURLOPT_URL            => $url,
            CURLOPT_RETURNTRANSFER => true,
            CURLOPT_TIMEOUT        => 30,
            CURLOPT_CONNECTTIMEOUT => 10,
            CURLOPT_HTTPHEADER     => ['Accept: application/json'],
        ]);

        $response = curl_exec($ch);
        $http_code = curl_getinfo($ch, CURLINFO_HTTP_CODE);
        $error = curl_error($ch);
        curl_close($ch);

        if ($error) {
            log_message('error', "Qpricing_cron: cURL hatası — {$error}");
            echo "HATA: {$error}\n";
            return;
        }

        if ($http_code !== 200) {
            log_message('error', "Qpricing_cron: HTTP {$http_code} — {$response}");
            echo "HATA: HTTP {$http_code}\n{$response}\n";
            return;
        }

        $data = json_decode($response, true);
        if (! $data || ! isset($data['pending_count'])) {
            log_message('error', 'Qpricing_cron: Geçersiz API yanıtı — ' . $response);
            echo "HATA: Geçersiz yanıt\n";
            return;
        }

        $pending = (int) $data['pending_count'];
        $notified = ! empty($data['notified']);
        $message = $data['message'] ?? '';

        log_message(
            'info',
            "Qpricing_cron: pending={$pending} notified=" . ($notified ? 'true' : 'false') . " — {$message}"
        );

        echo "OK: {$message}\n";
    }
}
