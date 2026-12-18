Practical test · sample invoices
Cognivra AIX · AI-native software engineer · November 2026

Contents
  invoices/invoice_01.txt ... invoice_10.txt   the 10 invoices, as plain text
  expected.json                                the expected result for each invoice

All suppliers, customers and amounts are invented.

Expected results
  - invoice_date is in ISO format (YYYY-MM-DD). It is null when the date written on the invoice is not a valid date.
  - currency is the ISO 4217 code (SAR, USD, EUR, DZD), whatever symbol the invoice uses.
  - Numbers are plain decimals with two places. The invoices use different number and date formats.
  - A discount is a line item with a negative amount.
  - status is "accepted" or "rejected". A rejected invoice carries a rejection_reason; your wording may differ, the cause should match.
  - For a rejected invoice, the fields hold the values as written on the invoice.

Validation rule
  An invoice is accepted when the sum of the line item amounts plus the tax amount equals the total,
  the invoice date is a valid date, and supplier name, invoice number, invoice date, currency and total are present.

Accuracy
  Score each field per invoice: supplier_name, invoice_number, invoice_date, currency, total, tax_amount,
  line_items (all lines correct) and status. Print the accuracy per field over the 10 invoices.
