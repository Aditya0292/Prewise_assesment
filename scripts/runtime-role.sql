-- Run as the migration/table owner, in the LeadPilot database only.
-- Provision the login separately using your deployment's secret manager,
-- then grant leadpilot_runtime to that login.
CREATE ROLE leadpilot_runtime NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO leadpilot_runtime;
GRANT SELECT ON TABLE public.alembic_version TO leadpilot_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
    public.leads, public.identities, public.inbound_events, public.messages,
    public.qualifications, public.decisions, public.activity_history,
    public.consent, public.reviews, public.outbox_actions, public.meetings,
    public.error_queue, public.feedback, public.verified_identity_links,
    public.intake_rate_limits, public.action_reservations,
    public.qualification_runs, public.clarification_timers,
    public.booking_offers, public.effect_attempts, public.simulated_effects,
    public.calendar_slot_claims, public.feedback_regressions, public.scoring_policies
TO leadpilot_runtime;
