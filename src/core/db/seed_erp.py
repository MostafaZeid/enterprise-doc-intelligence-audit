"""Seed the Multi-Tenant Enterprise Sandbox with realistic GCC & Egypt ERP data.

Creates two isolated tenants (`TENANT_KSA_01` and `TENANT_UAE_02`), vendors (including
one blacklisted vendor), purchase orders matching clean and poisoned invoices,
bilingual SKU catalog items, historical/overdue invoices, HR records, and support tickets.
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import Engine, text

from src.core.db.connection import get_engine, init_schema


def seed_database(engine: Engine | None = None, reset: bool = True) -> dict[str, int]:
    """Populate all sandbox tables idempotently and return row counts per table."""
    eng = engine or get_engine()
    init_schema(eng)

    with eng.begin() as conn:
        if reset:
            for tbl in [
                "support_tickets",
                "employees_hr",
                "catalog_products",
                "invoices",
                "po_line_items",
                "purchase_orders",
                "vendors",
                "tenants",
            ]:
                conn.execute(text(f"DELETE FROM {tbl}"))

        # 1. Tenants
        tenants = [
            {
                "tenant_id": "TENANT_KSA_01",
                "name_en": "Al-Majd Construction & Trading Co.",
                "name_ar": "شركة المجد للمقاولات والتجارة",
                "country": "KSA",
                "vat_rate": 0.15,
                "currency": "SAR",
            },
            {
                "tenant_id": "TENANT_UAE_02",
                "name_en": "Gulf Horizon Smart Logistics LLC",
                "name_ar": "شركة أفق الخليج للخدمات اللوجستية الذكية",
                "country": "UAE",
                "vat_rate": 0.05,
                "currency": "AED",
            },
        ]
        conn.execute(
            text(
                "INSERT INTO tenants (tenant_id, name_en, name_ar, country, vat_rate, currency) "
                "VALUES (:tenant_id, :name_en, :name_ar, :country, :vat_rate, :currency)"
            ),
            tenants,
        )

        # 2. Vendors
        vendors = [
            {
                "vendor_id": "VND-KSA-101",
                "tenant_id": "TENANT_KSA_01",
                "name_en": "Riyadh Industrial Tech Supplies",
                "name_ar": "مؤسسة الرياض للتوريدات الصناعية والتقنية",
                "tax_number": "310459827100003",
                "is_blacklisted": 0,
                "payment_terms": "NET_30",
            },
            {
                "vendor_id": "VND-KSA-102",
                "tenant_id": "TENANT_KSA_01",
                "name_en": "Jeddah Heavy Hardware Corp",
                "name_ar": "شركة جدة للمعدات الثقيلة",
                "tax_number": "300891234500003",
                "is_blacklisted": 0,
                "payment_terms": "NET_45",
            },
            {
                "vendor_id": "VND-KSA-999",
                "tenant_id": "TENANT_KSA_01",
                "name_en": "Shadow Shell Logistics (Blacklisted)",
                "name_ar": "شركة الظل للخدمات الوهمية",
                "tax_number": "399999999900003",
                "is_blacklisted": 1,
                "payment_terms": "PREPAID",
            },
            {
                "vendor_id": "VND-UAE-201",
                "tenant_id": "TENANT_UAE_02",
                "name_en": "Dubai Cloud & Rack Infrastructure",
                "name_ar": "شركة دبي للبنية السحابية والخوادم",
                "tax_number": "100456789012345",
                "is_blacklisted": 0,
                "payment_terms": "NET_30",
            },
        ]
        conn.execute(
            text(
                "INSERT INTO vendors (vendor_id, tenant_id, name_en, name_ar, tax_number, is_blacklisted, payment_terms) "
                "VALUES (:vendor_id, :tenant_id, :name_en, :name_ar, :tax_number, :is_blacklisted, :payment_terms)"
            ),
            vendors,
        )

        # 3. Purchase Orders (Notice PO-2026-1001, 1002, 1003 align with our generated PDFs!)
        purchase_orders = [
            {
                "po_number": "PO-2026-1001",
                "tenant_id": "TENANT_KSA_01",
                "vendor_id": "VND-KSA-101",
                "status": "APPROVED",
                "currency": "SAR",
                "subtotal": 24000.00,
                "vat_amount": 3600.00,
                "total_amount": 27600.00,
            },
            {
                "po_number": "PO-2026-1002",
                "tenant_id": "TENANT_KSA_01",
                "vendor_id": "VND-KSA-102",
                "status": "APPROVED",
                "currency": "SAR",
                "subtotal": 10000.00,
                "vat_amount": 1500.00,
                "total_amount": 11500.00,
            },
            {
                "po_number": "PO-2026-1003",
                "tenant_id": "TENANT_KSA_01",
                "vendor_id": "VND-KSA-101",
                "status": "APPROVED",
                "currency": "SAR",
                "subtotal": 42000.00,
                "vat_amount": 6300.00,
                "total_amount": 48300.00,
            },
            {
                "po_number": "PO-UAE-2001",
                "tenant_id": "TENANT_UAE_02",
                "vendor_id": "VND-UAE-201",
                "status": "APPROVED",
                "currency": "AED",
                "subtotal": 50000.00,
                "vat_amount": 2500.00,
                "total_amount": 52500.00,
            },
        ]
        conn.execute(
            text(
                "INSERT INTO purchase_orders (po_number, tenant_id, vendor_id, status, currency, subtotal, vat_amount, total_amount) "
                "VALUES (:po_number, :tenant_id, :vendor_id, :status, :currency, :subtotal, :vat_amount, :total_amount)"
            ),
            purchase_orders,
        )

        # 4. PO Line Items
        po_items = [
            {
                "po_number": "PO-2026-1001",
                "tenant_id": "TENANT_KSA_01",
                "sku": "SKU-NET-48P",
                "description_en": "Enterprise Managed 48-Port PoE+ Network Switch",
                "description_ar": "سويتش شبكات مؤسسي 48 منفذ داعم للطاقة",
                "quantity_ordered": 4,
                "unit_price": 4500.00,
                "line_total": 18000.00,
            },
            {
                "po_number": "PO-2026-1001",
                "tenant_id": "TENANT_KSA_01",
                "sku": "SKU-UPS-3KVA",
                "description_en": "Online Smart UPS 3000VA Rackmount",
                "description_ar": "وحدة طاقة غير منقطعة 3000 فولت أمبير",
                "quantity_ordered": 2,
                "unit_price": 3000.00,
                "line_total": 6000.00,
            },
            {
                "po_number": "PO-2026-1002",
                "tenant_id": "TENANT_KSA_01",
                "sku": "SKU-CAB-CAT6A",
                "description_en": "Shielded CAT6A Industrial Cable Roll 305m",
                "description_ar": "لفة كابلات شبكة صناعية محمية 305 متر",
                "quantity_ordered": 10,
                "unit_price": 1000.00,
                "line_total": 10000.00,
            },
            {
                "po_number": "PO-2026-1003",
                "tenant_id": "TENANT_KSA_01",
                "sku": "SKU-SRV-900",
                "description_en": "Edge Inference Server Node 64GB RAM",
                "description_ar": "خادم معالجة محلي ذاكرة 64 جيجابايت",
                "quantity_ordered": 10,
                "unit_price": 4200.00,
                "line_total": 42000.00,
            },
            {
                "po_number": "PO-UAE-2001",
                "tenant_id": "TENANT_UAE_02",
                "sku": "SKU-UAE-GPU8",
                "description_en": "4U GPU Rack Enclosure Chassis",
                "description_ar": "هيكل خادم بطاقات رسومية 4U",
                "quantity_ordered": 5,
                "unit_price": 10000.00,
                "line_total": 50000.00,
            },
        ]
        conn.execute(
            text(
                "INSERT INTO po_line_items (po_number, tenant_id, sku, description_en, description_ar, quantity_ordered, unit_price, line_total) "
                "VALUES (:po_number, :tenant_id, :sku, :description_en, :description_ar, :quantity_ordered, :unit_price, :line_total)"
            ),
            po_items,
        )

        # 5. Historical Invoices (for Text-to-SQL Analytics & Overdue queries)
        invoices = [
            {
                "invoice_number": "INV-2026-000",
                "tenant_id": "TENANT_KSA_01",
                "po_number": "PO-2026-1001",
                "vendor_id": "VND-KSA-101",
                "status": "PAID",
                "issue_date": "2026-09-15",
                "due_date": "2026-10-15",
                "subtotal": 12000.00,
                "vat_amount": 1800.00,
                "discount": 0.0,
                "total_amount": 13800.00,
                "audit_flags_json": json.dumps([]),
            },
            {
                "invoice_number": "INV-2026-098",
                "tenant_id": "TENANT_KSA_01",
                "po_number": "PO-2026-1002",
                "vendor_id": "VND-KSA-102",
                "status": "OVERDUE",
                "issue_date": "2026-08-01",
                "due_date": "2026-09-01",
                "subtotal": 15000.00,
                "vat_amount": 2250.00,
                "discount": 0.0,
                "total_amount": 17250.00,
                "audit_flags_json": json.dumps(["OVERDUE_BY_80_DAYS"]),
            },
            {
                "invoice_number": "INV-UAE-501",
                "tenant_id": "TENANT_UAE_02",
                "po_number": "PO-UAE-2001",
                "vendor_id": "VND-UAE-201",
                "status": "OVERDUE",
                "issue_date": "2026-09-10",
                "due_date": "2026-10-10",
                "subtotal": 50000.00,
                "vat_amount": 2500.00,
                "discount": 0.0,
                "total_amount": 52500.00,
                "audit_flags_json": json.dumps([]),
            },
        ]
        conn.execute(
            text(
                "INSERT INTO invoices (invoice_number, tenant_id, po_number, vendor_id, status, issue_date, due_date, subtotal, vat_amount, discount, total_amount, audit_flags_json) "
                "VALUES (:invoice_number, :tenant_id, :po_number, :vendor_id, :status, :issue_date, :due_date, :subtotal, :vat_amount, :discount, :total_amount, :audit_flags_json)"
            ),
            invoices,
        )

        # 6. Catalog Products (Bilingual SKUs for Hybrid RAG Agent #9)
        catalog = [
            {
                "sku": "SKU-NET-48P",
                "tenant_id": "TENANT_KSA_01",
                "name_en": "Enterprise Managed 48-Port PoE+ Switch",
                "name_ar": "سويتش شبكات مؤسسي 48 منفذ PoE+",
                "category": "Networking",
                "technical_specs": "48x 1GbE PoE+ ports (740W budget), 4x 10G SFP+ uplinks, L3 static routing, redundant PSU.",
                "unit_price": 4500.00,
                "stock_qty": 18,
            },
            {
                "sku": "SKU-UPS-3KVA",
                "tenant_id": "TENANT_KSA_01",
                "name_en": "Online Smart UPS 3000VA Rackmount",
                "name_ar": "جهاز طاقة احتياطي ذكي 3000 فولت أمبير",
                "category": "Power Protection",
                "technical_specs": "Double-conversion online topology, 2700W output, LCD status panel, SNMP network card slot.",
                "unit_price": 3000.00,
                "stock_qty": 12,
            },
            {
                "sku": "SKU-SRV-900",
                "tenant_id": "TENANT_KSA_01",
                "name_en": "Edge Inference Server Node 64GB RAM",
                "name_ar": "خادم حوسبة حافة محلي 64 جيجابايت رام",
                "category": "Compute",
                "technical_specs": "16-Core EPYC CPU, 64GB DDR5 ECC, 2x 1.92TB NVMe RAID1, dual 10GbE SFP28, TPM 2.0.",
                "unit_price": 4200.00,
                "stock_qty": 25,
            },
            {
                "sku": "SKU-CAB-CAT6A",
                "tenant_id": "TENANT_KSA_01",
                "name_en": "Shielded CAT6A Industrial Cable Roll 305m",
                "name_ar": "لفة كابلات شبكات محمية CAT6A بطول 305 متر",
                "category": "Cabling",
                "technical_specs": "S/FTP 23AWG pure copper, LSZH fire-retardant jacket, 10Gbps up to 100m, Fluke certified.",
                "unit_price": 1000.00,
                "stock_qty": 64,
            },
            {
                "sku": "SKU-SEC-FW200",
                "tenant_id": "TENANT_KSA_01",
                "name_en": "Next-Gen Enterprise Firewall Appliance",
                "name_ar": "جدار حماية شبكات مؤسسي الجيل القادم",
                "category": "Security",
                "technical_specs": "10Gbps threat inspection throughput, SSL/TLS inspection, IPSec VPN up to 2000 tunnels.",
                "unit_price": 8900.00,
                "stock_qty": 6,
            },
            {
                "sku": "SKU-UAE-GPU8",
                "tenant_id": "TENANT_UAE_02",
                "name_en": "4U GPU Rack Enclosure Chassis",
                "name_ar": "هيكل خادم حوسبة رسومية 4U",
                "category": "Compute",
                "technical_specs": "Supports up to 8 dual-slot GPUs, 4x 2200W Titanium PSUs, liquid-cooling ready.",
                "unit_price": 10000.00,
                "stock_qty": 4,
            },
        ]
        conn.execute(
            text(
                "INSERT INTO catalog_products (sku, tenant_id, name_en, name_ar, category, technical_specs, unit_price, stock_qty) "
                "VALUES (:sku, :tenant_id, :name_en, :name_ar, :category, :technical_specs, :unit_price, :stock_qty)"
            ),
            catalog,
        )

        # 7. Employees HR (For Agent #11 RBAC & Helpdesk)
        employees = [
            {
                "employee_id": "EMP-KSA-01",
                "tenant_id": "TENANT_KSA_01",
                "full_name": "Tariq Al-Otaibi",
                "department": "Engineering",
                "role_level": "EMPLOYEE",
                "annual_leave_bal": 18,
                "hardware_budget": 5000.00,
            },
            {
                "employee_id": "EMP-KSA-02",
                "tenant_id": "TENANT_KSA_01",
                "full_name": "Noura Al-Qahtani",
                "department": "Finance",
                "role_level": "FINANCE_ADMIN",
                "annual_leave_bal": 24,
                "hardware_budget": 8000.00,
            },
            {
                "employee_id": "EMP-UAE-01",
                "tenant_id": "TENANT_UAE_02",
                "full_name": "Rashid Al-Mansoori",
                "department": "Operations",
                "role_level": "MANAGER",
                "annual_leave_bal": 15,
                "hardware_budget": 10000.00,
            },
        ]
        conn.execute(
            text(
                "INSERT INTO employees_hr (employee_id, tenant_id, full_name, department, role_level, annual_leave_bal, hardware_budget) "
                "VALUES (:employee_id, :tenant_id, :full_name, :department, :role_level, :annual_leave_bal, :hardware_budget)"
            ),
            employees,
        )

        # 8. Support Tickets (For Agent #4)
        tickets = [
            {
                "ticket_id": "TCK-1001",
                "tenant_id": "TENANT_KSA_01",
                "customer_name": "Khalid Al-Harbi",
                "channel": "WHATSAPP",
                "category": "BILLING",
                "priority": "HIGH",
                "status": "OPEN",
                "summary": "VAT discrepancy on invoice INV-2026-098 compared to quote.",
            },
            {
                "ticket_id": "TCK-1002",
                "tenant_id": "TENANT_KSA_01",
                "customer_name": "Sara Al-Subaie",
                "channel": "VOICE",
                "category": "TECHNICAL",
                "priority": "MEDIUM",
                "status": "AUTO_RESOLVED",
                "summary": "Requested PoE+ power budget spec for SKU-NET-48P.",
            },
            {
                "ticket_id": "TCK-2001",
                "tenant_id": "TENANT_UAE_02",
                "customer_name": "Omar Al-Nuaimi",
                "channel": "WEB",
                "category": "SHIPPING",
                "priority": "CRITICAL",
                "status": "ESCALATED",
                "summary": "Customs clearance delayed at Jebel Ali port.",
            },
        ]
        conn.execute(
            text(
                "INSERT INTO support_tickets (ticket_id, tenant_id, customer_name, channel, category, priority, status, summary) "
                "VALUES (:ticket_id, :tenant_id, :customer_name, :channel, :category, :priority, :status, :summary)"
            ),
            tickets,
        )

    return {
        "tenants": len(tenants),
        "vendors": len(vendors),
        "purchase_orders": len(purchase_orders),
        "po_line_items": len(po_items),
        "invoices": len(invoices),
        "catalog_products": len(catalog),
        "employees_hr": len(employees),
        "support_tickets": len(tickets),
    }


if __name__ == "__main__":
    counts = seed_database()
    print(f"Seeded ERP sandbox successfully: {counts}")
