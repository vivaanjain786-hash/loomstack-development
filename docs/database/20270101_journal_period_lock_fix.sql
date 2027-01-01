BEGIN;
ALTER FUNCTION public.guard_journal_header() SECURITY DEFINER; ALTER FUNCTION public.guard_journal_header() SET search_path TO pg_catalog, public; REVOKE ALL ON FUNCTION public.guard_journal_header() FROM PUBLIC;
COMMIT;
