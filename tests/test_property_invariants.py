import unicodedata
import uuid

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
import pytest

from crypto import decrypt_text, encrypt_text
from ledger import post_double_entry
from models import LedgerEntry, LedgerTransaction
from security import normalize_phone_e164, normalize_unicode, parse_money_pesewas


@given(st.integers(min_value=1, max_value=10_000_000))
@settings(max_examples=40)
def test_money_pesewas_decimal_exact_roundtrip(pesewas):
    ghs_str = f"{pesewas // 100}.{pesewas % 100:02d}"
    parsed = parse_money_pesewas(ghs=ghs_str, allow_zero=False, max_pesewas=10_000_000)
    assert parsed == pesewas


@given(st.sampled_from(["NaN", "Infinity", "-5.00", "0.00", "abc", "-1", ""]))
def test_money_pesewas_rejects_invalid_inputs(bad_val):
    with pytest.raises(ValueError):
        parse_money_pesewas(ghs=bad_val, allow_zero=False)


@given(st.from_regex(r"[0-9]{9}", fullmatch=True))
@settings(max_examples=30)
def test_ghana_phone_e164_normalization(nine_digits):
    local_fmt = f"0{nine_digits}"
    intl_fmt = f"+233{nine_digits}"
    assert normalize_phone_e164(local_fmt) == intl_fmt
    assert normalize_phone_e164(intl_fmt) == intl_fmt


@given(st.text(min_size=0, max_size=80))
@settings(max_examples=30)
def test_unicode_normalization_nfkc_idempotent(raw_text):
    norm = normalize_unicode(raw_text)
    assert norm == unicodedata.normalize("NFKC", norm)
    assert normalize_unicode(norm) == norm


@given(
    plaintext=st.text(min_size=1, max_size=100),
    aad=st.text(min_size=1, max_size=40),
)
@settings(max_examples=25, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_aes_gcm_roundtrip_and_aad_isolation(app, plaintext, aad):
    with app.app_context():
        enc = encrypt_text(plaintext, aad=aad)
        assert decrypt_text(enc, aad=aad) == plaintext
        with pytest.raises(Exception):
            decrypt_text(enc, aad=aad + "_tampered")


@given(st.integers(min_value=1, max_value=1_000_000))
@settings(max_examples=20, suppress_health_check=[HealthCheck.function_scoped_fixture])
def test_double_entry_ledger_always_balances(app, factories, amount):
    with app.app_context():
        tx = post_double_entry(
            event_type="PROP_TEST",
            reference=f"PROP_{uuid.uuid4().hex}",
            legs=[
                ("DEBIT_ACCT", "DEBIT", amount),
                ("CREDIT_ACCT", "CREDIT", amount),
            ],
        )
        assert isinstance(tx, LedgerTransaction)
        entries = LedgerEntry.query.filter_by(transaction_id=tx.id).all()
        debits = sum(e.amount_pesewas for e in entries if e.direction == "DEBIT")
        credits = sum(e.amount_pesewas for e in entries if e.direction == "CREDIT")
        assert debits == credits == amount

        with pytest.raises(ValueError):
            post_double_entry(
                event_type="UNBALANCED",
                reference=f"BAD_{amount}",
                legs=[("A", "DEBIT", amount), ("B", "CREDIT", amount + 1)],
            )
