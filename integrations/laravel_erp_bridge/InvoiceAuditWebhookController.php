<?php

namespace App\Http\Controllers\Integrations;

use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Http;

/**
 * Production Brownfield Sidecar Bridge for Laravel ERP / Invoice Ninja.
 * Verifies inbound HMAC-SHA256 webhook signatures and forwards vendor invoices
 * to the Python FastAPI 3-Way PO Audit sidecar without blocking PHP-FPM workers.
 */
class InvoiceAuditWebhookController
{
    public function auditUploadedInvoice(Request $request): JsonResponse
    {
        $signature = (string) $request->header('X-Hub-Signature-256', '');
        $secret    = (string) config('services.ai_audit_sidecar.webhook_secret', '');
        $expected  = 'sha256=' . hash_hmac('sha256', $request->getContent(), $secret);

        if ($secret !== '' && ! hash_equals($expected, $signature)) {
            return response()->json(['error' => 'Invalid HMAC signature'], 401);
        }

        $validated = $request->validate([
            'tenant_id'     => ['required', 'string', 'max:64'],
            'document_path' => ['required', 'string', 'max:255'],
        ]);

        $response = Http::timeout(30)
            ->baseUrl((string) config('services.ai_audit_sidecar.url', 'http://127.0.0.1:8011'))
            ->post('/api/v1/invoices/audit', [
                'tenant_id'      => $validated['tenant_id'],
                'document_path'  => $validated['document_path'],
                'audit_mode'     => 'STRICT_ERP_3WAY',
                'persist_to_erp' => true,
            ]);

        return response()->json($response->json(), $response->status());
    }
}
