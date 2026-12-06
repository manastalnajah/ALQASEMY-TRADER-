-- Ensure risk_state can generate new primary keys on existing installations.
-- Preserve all existing IDs and rows; an empty table starts at ID 1.
CREATE SEQUENCE IF NOT EXISTS public.risk_state_id_seq;

SELECT setval(
    'public.risk_state_id_seq',
    GREATEST(COALESCE(MAX(id), 0), 1),
    COALESCE(MAX(id), 0) > 0
)
FROM public.risk_state;

ALTER TABLE public.risk_state
    ALTER COLUMN id SET DEFAULT nextval('public.risk_state_id_seq'::regclass);

ALTER SEQUENCE public.risk_state_id_seq
    OWNED BY public.risk_state.id;
