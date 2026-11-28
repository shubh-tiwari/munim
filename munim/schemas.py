"""Typed plan that Claude produces from a voice note, chat message or bill photo.

Claude never touches the database and never does arithmetic. It only turns
free-form input into this plan; `engine.py` validates and executes it.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

ActionType = Literal[
    "create_sale",       # bill a party: invoice + ledger debit + stock out
    "record_payment",    # party paid us: ledger credit
    "send_reminder",     # WhatsApp one party, or every overdue party, their pending dues + UPI link
    "record_purchase",   # supplier bill / delivery challan: stock in + supplier ledger + rate check
    "add_stock",         # quick stock correction without a bill
    "record_expense",    # shop expense paid out: rent, salary, diesel, bijli, transport...
    "check_balance",     # read-only: what does party X owe / who owes most
    "check_stock",       # read-only: how much of item Y is left
    "business_summary",  # read-only: sales, margin, collections, dead stock for a period
]

READ_ONLY_ACTIONS = {"check_balance", "check_stock", "business_summary"}

ExpenseCategory = Literal[
    "rent", "salary", "transport", "fuel", "electricity", "phone_internet", "loading_labour",
    "repairs", "office", "tea_snacks", "bank_charges", "other",
]

Period = Literal["today", "this_week", "this_month", "last_month", "last_30_days", "this_year"]


class LineItem(BaseModel):
    item: str = Field(description="Item name exactly as written in the catalog")
    quantity: float
    rate: Optional[float] = Field(
        description="Per-unit price before GST, only if stated (spoken or printed on the bill); otherwise null"
    )
    batch: Optional[str] = Field(description="Batch / lot number if printed on a bill, else null")


class Action(BaseModel):
    type: ActionType
    party: Optional[str] = Field(
        description="Party name exactly as in the party list if it clearly matches one, else the name as spoken/printed"
    )
    items: list[LineItem] = Field(description="For create_sale / record_purchase / add_stock / check_stock; else empty")
    credit_days: Optional[int] = Field(description="Credit / udhaar period in days for a sale, if mentioned")
    amount: Optional[float] = Field(description="Rupee amount for record_payment")
    payment_mode: Optional[str] = Field(description="cash / upi / cheque / bank, if mentioned")
    generate_eway_bill: bool = Field(description="True if the owner asked for an e-way bill")
    send_payment_link: bool = Field(description="True if the owner asked to send the bill / payment link to the party")
    vehicle_number: Optional[str] = Field(description="Vehicle / truck number, if mentioned")
    overdue_days: Optional[int] = Field(
        description="send_reminder to everyone with dues older than this many days (party null), e.g. 45"
    )
    bill_number: Optional[str] = Field(description="Supplier's bill / challan number for record_purchase")
    bill_total: Optional[float] = Field(description="Grand total printed on the supplier bill, for cross-checking")
    period: Optional[Period] = Field(description="Time period for business_summary")
    expense_category: Optional[ExpenseCategory] = Field(description="For record_expense")
    note: Optional[str] = Field(description="Short free-text note for record_expense, e.g. 'truck UP32 diesel'")


class Plan(BaseModel):
    language: str = Field(description="Language the owner used, e.g. Hinglish, Hindi, Gujarati, Tamil")
    actions: list[Action]
    needs_clarification: bool = Field(
        description="True only if a required detail (party, item or quantity) is missing or ambiguous"
    )
    clarification_question: Optional[str] = Field(
        description="Short question back to the owner, in their language, if needs_clarification"
    )
    confirmation_text: str = Field(
        description="One or two short lines in the owner's language restating what will be done. No totals."
    )
