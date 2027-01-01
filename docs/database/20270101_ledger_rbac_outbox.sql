BEGIN;
REVOKE UPDATE, DELETE, TRUNCATE ON public.stock_movement FROM loomstack_app;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.permission, public.role_permission, public.loomstack_dummy_seed_registry FROM loomstack_app;
CREATE POLICY outbox_message_parent_scope ON public.outbox_message FOR ALL TO loomstack_app USING (public.loomstack_context_is_valid() AND current_setting('loomstack.principal_type', true) = 'internal' AND EXISTS (SELECT 1 FROM public.business_event parent WHERE parent.event_id = outbox_message.event_id)) WITH CHECK (public.loomstack_context_is_valid() AND current_setting('loomstack.principal_type', true) = 'internal' AND EXISTS (SELECT 1 FROM public.business_event parent WHERE parent.event_id = outbox_message.event_id));
COMMIT;
