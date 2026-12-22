# Joining the ERP tables

Customers.Customer_ID identifies the buyer on each invoice. One customer can have many invoices. Each payment, credit note, dispute, collection activity and inbound email belongs to one invoice through Invoice_ID and must repeat its Customer_ID. Match Sender_Email to Contact_Email. Thread_ID groups replies about the same invoice.

Aggregate payments and approved credits **separately by Invoice_ID** before left joining to invoices. Use zero for absent totals. Joining raw payment and credit rows together would double count amounts on installment invoices. Disputes, messages and collection events never reduce the ledger.

For each invoice compute gross minus payments minus approved credits. Zero means settled. A positive residual below gross means partial settlement. The full gross still open means unpaid. An open dispute flags an invoice independently of its settlement state. Disputed_Amount is a portion of the residual, not an additional receivable.

For exclusive reporting classify settled first, then open disputes, then remaining partials. Split remaining unpaid invoices by cutoff minus Due_Date. Negative days mean not due, zero means due today, and positive days measure delinquency. The value aging table includes every positive balance exactly once regardless of dispute status.

Collection Rules is a standalone policy table. Match historical levels to Reminder_Level for interpretation. Ranges include both endpoints. A blank upper bound is unlimited. History records prior ERP actions and does not imply authorization for future action.
