-- Lectura con usuario del buscador INDEC + DPO en la página publicada.
-- 25/12/2026. Las cuatro tablas tienen RLS prendida y ninguna policy: hoy solo
-- las lee el server local. Mismo criterio que politicas_rls.sql: se lee con
-- sesión, nunca con `anon`. Las *_revisiones quedan cerradas: la página no las usa.
-- SIN APLICAR: es un cambio de permisos en producción, va con el OK de Juan.
create policy indec_op_conceptos_auth_read on public.indec_op_conceptos for select to authenticated using (true);
create policy indec_op_valores_auth_read   on public.indec_op_valores   for select to authenticated using (true);
create policy dpo_conceptos_auth_read      on public.dpo_conceptos      for select to authenticated using (true);
create policy dpo_valores_auth_read        on public.dpo_valores        for select to authenticated using (true);
