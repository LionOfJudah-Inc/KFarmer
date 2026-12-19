from sqlalchemy import text

from observability import logger

POSTGRES_RLS_STATEMENTS = [
    """
    CREATE OR REPLACE FUNCTION kfarmer_current_uid() RETURNS INTEGER AS $$
    BEGIN
        RETURN NULLIF(current_setting('app.current_user_id', true), '')::INTEGER;
    EXCEPTION WHEN others THEN
        RETURN NULL;
    END;
    $$ LANGUAGE plpgsql STABLE;
    """,
    """
    CREATE OR REPLACE FUNCTION kfarmer_is_admin() RETURNS BOOLEAN AS $$
    BEGIN
        RETURN COALESCE(NULLIF(current_setting('app.is_admin', true), ''), 'false')::BOOLEAN;
    EXCEPTION WHEN others THEN
        RETURN FALSE;
    END;
    $$ LANGUAGE plpgsql STABLE;
    """,
    """
    CREATE OR REPLACE FUNCTION kfarmer_forbid_ledger_mutation() RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'Immutable double-entry ledger rows cannot be updated or deleted';
    END;
    $$ LANGUAGE plpgsql;
    """,
    "DROP TRIGGER IF EXISTS trg_ledger_tx_immutable ON ledger_transactions;",
    """
    CREATE TRIGGER trg_ledger_tx_immutable
    BEFORE UPDATE OR DELETE ON ledger_transactions
    FOR EACH ROW EXECUTE FUNCTION kfarmer_forbid_ledger_mutation();
    """,
    "DROP TRIGGER IF EXISTS trg_ledger_entry_immutable ON ledger_entries;",
    """
    CREATE TRIGGER trg_ledger_entry_immutable
    BEFORE UPDATE OR DELETE ON ledger_entries
    FOR EACH ROW EXECUTE FUNCTION kfarmer_forbid_ledger_mutation();
    """,
    "ALTER TABLE wallet_accounts ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE wallet_accounts NO FORCE ROW LEVEL SECURITY;",
    "DROP POLICY IF EXISTS p_wallet_accounts_owner ON wallet_accounts;",
    """
    CREATE POLICY p_wallet_accounts_owner ON wallet_accounts
    USING (kfarmer_is_admin() OR user_id = kfarmer_current_uid())
    WITH CHECK (kfarmer_is_admin() OR user_id = kfarmer_current_uid());
    """,
    "ALTER TABLE wallet_transactions ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE wallet_transactions NO FORCE ROW LEVEL SECURITY;",
    "DROP POLICY IF EXISTS p_wallet_tx_owner ON wallet_transactions;",
    """
    CREATE POLICY p_wallet_tx_owner ON wallet_transactions
    USING (kfarmer_is_admin() OR user_id = kfarmer_current_uid())
    WITH CHECK (kfarmer_is_admin() OR user_id = kfarmer_current_uid());
    """,
    "ALTER TABLE orders ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE orders NO FORCE ROW LEVEL SECURITY;",
    "DROP POLICY IF EXISTS p_orders_party ON orders;",
    """
    CREATE POLICY p_orders_party ON orders
    USING (
        kfarmer_is_admin()
        OR buyer_id = kfarmer_current_uid()
        OR EXISTS (
            SELECT 1 FROM seller_profiles sp
            WHERE sp.id = orders.seller_id AND sp.user_id = kfarmer_current_uid()
        )
    )
    WITH CHECK (
        kfarmer_is_admin()
        OR buyer_id = kfarmer_current_uid()
        OR EXISTS (
            SELECT 1 FROM seller_profiles sp
            WHERE sp.id = orders.seller_id AND sp.user_id = kfarmer_current_uid()
        )
    );
    """,
    "ALTER TABLE chat_threads ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE chat_threads NO FORCE ROW LEVEL SECURITY;",
    "DROP POLICY IF EXISTS p_chat_threads_party ON chat_threads;",
    """
    CREATE POLICY p_chat_threads_party ON chat_threads
    USING (
        kfarmer_is_admin()
        OR buyer_id = kfarmer_current_uid()
        OR EXISTS (
            SELECT 1 FROM seller_profiles sp
            WHERE sp.id = chat_threads.seller_id AND sp.user_id = kfarmer_current_uid()
        )
    )
    WITH CHECK (
        kfarmer_is_admin()
        OR buyer_id = kfarmer_current_uid()
        OR EXISTS (
            SELECT 1 FROM seller_profiles sp
            WHERE sp.id = chat_threads.seller_id AND sp.user_id = kfarmer_current_uid()
        )
    );
    """,
    "ALTER TABLE chat_messages ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE chat_messages NO FORCE ROW LEVEL SECURITY;",
    "DROP POLICY IF EXISTS p_chat_messages_party ON chat_messages;",
    """
    CREATE POLICY p_chat_messages_party ON chat_messages
    USING (
        kfarmer_is_admin()
        OR EXISTS (
            SELECT 1 FROM chat_threads ct
            LEFT JOIN seller_profiles sp ON sp.id = ct.seller_id
            WHERE ct.id = chat_messages.thread_id
              AND (ct.buyer_id = kfarmer_current_uid() OR sp.user_id = kfarmer_current_uid())
        )
    )
    WITH CHECK (
        kfarmer_is_admin()
        OR sender_id = kfarmer_current_uid()
    );
    """,
    "ALTER TABLE saved_items ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE saved_items NO FORCE ROW LEVEL SECURITY;",
    "DROP POLICY IF EXISTS p_saved_items_owner ON saved_items;",
    """
    CREATE POLICY p_saved_items_owner ON saved_items
    USING (kfarmer_is_admin() OR user_id = kfarmer_current_uid())
    WITH CHECK (kfarmer_is_admin() OR user_id = kfarmer_current_uid());
    """,
    "ALTER TABLE saved_search_alerts ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE saved_search_alerts NO FORCE ROW LEVEL SECURITY;",
    "DROP POLICY IF EXISTS p_saved_alerts_owner ON saved_search_alerts;",
    """
    CREATE POLICY p_saved_alerts_owner ON saved_search_alerts
    USING (kfarmer_is_admin() OR user_id = kfarmer_current_uid())
    WITH CHECK (kfarmer_is_admin() OR user_id = kfarmer_current_uid());
    """,
    "ALTER TABLE support_tickets ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE support_tickets NO FORCE ROW LEVEL SECURITY;",
    "DROP POLICY IF EXISTS p_support_tickets_owner ON support_tickets;",
    """
    CREATE POLICY p_support_tickets_owner ON support_tickets
    USING (kfarmer_is_admin() OR user_id = kfarmer_current_uid())
    WITH CHECK (kfarmer_is_admin() OR user_id = kfarmer_current_uid());
    """,
    "ALTER TABLE push_subscriptions ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE push_subscriptions NO FORCE ROW LEVEL SECURITY;",
    "DROP POLICY IF EXISTS p_push_subs_owner ON push_subscriptions;",
    """
    CREATE POLICY p_push_subs_owner ON push_subscriptions
    USING (kfarmer_is_admin() OR user_id = kfarmer_current_uid())
    WITH CHECK (kfarmer_is_admin() OR user_id = kfarmer_current_uid());
    """,
]


def apply_postgres_security_policies(db_session):
    """Apply PostgreSQL Row-Level Security policies and immutable ledger triggers."""
    bind = db_session.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return False
    for stmt in POSTGRES_RLS_STATEMENTS:
        db_session.execute(text(stmt))
    db_session.commit()
    logger.info("Applied PostgreSQL Row-Level Security policies and immutable ledger triggers.")
    return True


def set_rls_context(db_session, user_id=None, is_admin=False):
    """Bind current tenant user_id and admin flag into PostgreSQL transaction-local settings."""
    bind = db_session.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return
    uid_val = str(int(user_id)) if user_id is not None else ""
    adm_val = "true" if is_admin else "false"
    db_session.execute(text("SELECT set_config('app.current_user_id', :uid, true)"), {"uid": uid_val})
    db_session.execute(text("SELECT set_config('app.is_admin', :adm, true)"), {"adm": adm_val})
