# ERP data dictionary

IDs and references are text. Amounts and limits use EUR with two decimals. Dates use YYYY-MM-DD. Blank optional fields indicate no value.

## Customers

| Field | Type | Meaning |
|---|---|---|
| Customer_ID | Text | Buyer key |
| Customer_Name | Text | Trading name |
| Country | Text | EU market |
| City | Text | Billing city |
| Industry | Text | Business sector |
| Customer_Segment | Text | Size tier |
| Contact_Name | Text | Accounts payable contact |
| Contact_Email | Text | Reserved contact address |
| Payment_Terms_Days | Integer | Calendar days from issue |
| Credit_Limit | EUR | Indicative exposure limit |
| Customer_Since | Date | Relationship start |
| Customer_Status | Text | Account state |

## Invoices

| Field | Type | Meaning |
|---|---|---|
| Invoice_ID | Text | Document key |
| Customer_ID | Text | Buyer reference |
| Invoice_Date | Date | Issue date |
| Due_Date | Date | Contractual deadline |
| Purchase_Order_Number | Text | Buyer order reference |
| Invoice_Description | Text | Goods supplied |
| Currency | Text | EUR |
| Net_Amount | EUR | Before VAT |
| Tax_Amount | EUR | German VAT |
| Gross_Amount | EUR | Net plus tax |

## Payments

| Field | Type | Meaning |
|---|---|---|
| Payment_ID | Text | Receipt key |
| Invoice_ID | Text | Document reference |
| Customer_ID | Text | Buyer reference |
| Payment_Date | Date | Posting date |
| Payment_Amount | EUR | Cash applied |
| Currency | Text | EUR |
| Payment_Method | Text | Transfer or debit |
| Payment_Reference | Text | Bank matching reference |

## Credit Notes

| Field | Type | Meaning |
|---|---|---|
| Credit_Note_ID | Text | Adjustment key |
| Invoice_ID | Text | Document reference |
| Customer_ID | Text | Buyer reference |
| Credit_Note_Date | Date | Entry date |
| Credit_Note_Amount | EUR | Gross credit requested |
| Currency | Text | EUR |
| Credit_Note_Reason | Text | Adjustment basis |
| Approval_Status | Text | Approved reduces balance, Pending and Rejected do not |

## Disputes

| Field | Type | Meaning |
|---|---|---|
| Dispute_ID | Text | Case key |
| Invoice_ID | Text | Document reference |
| Customer_ID | Text | Buyer reference |
| Dispute_Date | Date | Date raised |
| Disputed_Amount | EUR | Amount challenged |
| Dispute_Category | Text | Issue type |
| Dispute_Description | Text | Buyer concern |
| Dispute_Status | Text | Open or Resolved |
| Resolution_Date | Date | Closure date if resolved |
| Resolution_Notes | Text | Closure explanation if resolved |

## Collection History

| Field | Type | Meaning |
|---|---|---|
| Activity_ID | Text | Event key |
| Invoice_ID | Text | Document reference |
| Customer_ID | Text | Buyer reference |
| Activity_Date | Date | Event date |
| Activity_Type | Text | Historical action |
| Communication_Channel | Text | Email or internal review |
| Activity_Status | Text | Sent or awaiting approval |
| Reminder_Level | Integer | Policy stage from 0 to 5 |
| Activity_Notes | Text | ERP event summary |

## Customer Emails

| Field | Type | Meaning |
|---|---|---|
| Email_ID | Text | Reply key |
| Thread_ID | Text | Conversation identifier |
| Customer_ID | Text | Buyer reference |
| Invoice_ID | Text | Document reference |
| Received_Date | Date | Inbound date |
| Sender_Email | Text | Buyer contact address |
| Email_Subject | Text | Subject line |
| Email_Body | Text | Synthetic reply text |
| Expected_Response_Category | Text | Ground truth for scoring only |

## Collection Rules

| Field | Type | Meaning |
|---|---|---|
| Rule_ID | Text | Policy key |
| Rule_Name | Text | Display title |
| Minimum_Days_Overdue | Integer | Inclusive lower bound in days |
| Maximum_Days_Overdue | Integer | Inclusive upper bound or blank |
| Action_Type | Text | Suggested action |
| Reminder_Level | Integer | Stage from 0 to 5 |
| Approval_Required | Boolean | Human review required |
| Exclude_Active_Disputes | Boolean | Skip open disputes |
| Minimum_Reminder_Interval_Days | Integer | Minimum gap between reminders |
| Rule_Status | Text | Policy state |

