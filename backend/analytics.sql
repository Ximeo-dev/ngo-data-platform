CREATE SCHEMA IF NOT EXISTS analytics;

CREATE OR REPLACE VIEW analytics.payments AS
SELECT p.id AS payment_id, p.date AS payment_date, p.time AS paid_time, p.donor AS donor_id,
       coalesce(pr.label,p.program) AS program, p.campaign_id,
       coalesce(crm.campaign,p.campaign) AS campaign, coalesce(ch.label,p.channel) AS channel,
       CASE p.status WHEN 'paid' THEN 'Оплачено' WHEN 'pending' THEN 'В обработке' ELSE 'Ошибка' END AS status,
       CASE p.kind WHEN 'payment' THEN 'Пожертвование' ELSE 'Возврат' END AS operation_type, p.recurring,
       (p.amount / 100.0)::numeric(18,2) AS amount_rub,
       (CASE WHEN p.status='paid' AND p.kind='payment' THEN p.amount ELSE 0 END / 100.0)::numeric(18,2) AS gross_rub,
       (CASE WHEN p.status='paid' AND p.kind='payment' THEN p.fee ELSE 0 END / 100.0)::numeric(18,2) AS fee_rub,
       (CASE WHEN p.status='paid' AND p.kind='refund' THEN p.amount ELSE 0 END / 100.0)::numeric(18,2) AS refund_rub,
       (CASE WHEN p.status<>'paid' THEN 0 WHEN p.kind='refund' THEN -p.amount ELSE p.amount-p.fee END / 100.0)::numeric(18,2) AS net_rub,
       p.original_id AS original_payment_id
FROM public.payments AS p
LEFT JOIN public.program_dictionary AS pr ON pr.code=p.program
LEFT JOIN public.channel_dictionary AS ch ON ch.code=p.channel
LEFT JOIN public.crm_campaigns AS crm ON crm.id=p.campaign_id;

CREATE OR REPLACE VIEW analytics.expenses AS
SELECT e.id AS expense_id, e.date AS expense_date, coalesce(pr.label,e.program) AS program,
       e.category, (e.amount / 100.0)::numeric(18,2) AS amount_rub
FROM public.expenses AS e LEFT JOIN public.program_dictionary AS pr ON pr.code=e.program;

CREATE OR REPLACE VIEW analytics.aid AS
SELECT a.id AS aid_id, a.date AS aid_date, coalesce(pr.label,a.program) AS program,
       a.recipient AS family_id, a.result AS service, a.expense_id
FROM public.aid AS a LEFT JOIN public.program_dictionary AS pr ON pr.code=a.program;

CREATE OR REPLACE VIEW analytics.crm_campaigns AS
SELECT c.id AS campaign_id, c.campaign, coalesce(pr.label,c.program) AS program, c.owner, c.start_date
FROM public.crm_campaigns AS c LEFT JOIN public.program_dictionary AS pr ON pr.code=c.program;

CREATE OR REPLACE VIEW analytics.crm_events AS
SELECT e.id AS event_id, e.date AS event_date, e.campaign_id, c.campaign, c.program, e.event_type, e.registrations
FROM public.crm_events AS e JOIN analytics.crm_campaigns AS c USING(campaign_id);

CREATE OR REPLACE VIEW analytics.traffic_daily AS
SELECT t.id AS traffic_id, t.date AS visit_date, t.campaign_id, c.campaign, c.program, t.visits
FROM public.traffic_daily AS t LEFT JOIN analytics.crm_campaigns AS c USING(campaign_id);

-- Keep independent dates for the three event streams. A payment must never be multiplied by an aid join.
CREATE OR REPLACE VIEW analytics.monthly_finance AS
WITH receipts AS (
    SELECT date_trunc('month',payment_date)::date AS month, count(*) FILTER (WHERE gross_rub>0) AS donations,
           sum(gross_rub) AS gross_rub, sum(fee_rub) AS fees_rub, sum(refund_rub) AS refunds_rub, sum(net_rub) AS net_rub
    FROM analytics.payments GROUP BY 1
), spending AS (
    SELECT date_trunc('month',expense_date)::date AS month, sum(amount_rub) AS expenses_rub
    FROM analytics.expenses GROUP BY 1
), help AS (
    SELECT date_trunc('month',aid_date)::date AS month, count(DISTINCT family_id) AS families, count(*) AS aid_facts
    FROM analytics.aid GROUP BY 1
), months AS (
    SELECT month FROM receipts UNION SELECT month FROM spending UNION SELECT month FROM help
)
SELECT m.month, coalesce(r.donations,0) AS donations, coalesce(r.gross_rub,0)::numeric(18,2) AS gross_rub,
       coalesce(r.fees_rub,0)::numeric(18,2) AS fees_rub, coalesce(r.refunds_rub,0)::numeric(18,2) AS refunds_rub,
       coalesce(r.net_rub,0)::numeric(18,2) AS net_rub, coalesce(s.expenses_rub,0)::numeric(18,2) AS expenses_rub,
       coalesce(h.families,0) AS families, coalesce(h.aid_facts,0) AS aid_facts
FROM months AS m LEFT JOIN receipts AS r USING(month) LEFT JOIN spending AS s USING(month) LEFT JOIN help AS h USING(month);

CREATE OR REPLACE VIEW analytics.campaign_performance AS
WITH receipts AS (
    SELECT date_trunc('month',p.date)::date AS month, p.campaign_id,
           count(*) FILTER (WHERE p.status='paid' AND p.kind='payment') AS donations,
           count(*) FILTER (WHERE p.status='paid' AND p.kind='payment' AND ch.online) AS online_donations,
           sum(CASE WHEN p.status='paid' AND p.kind='payment' THEN p.amount ELSE 0 END) AS gross,
           sum(CASE WHEN p.status<>'paid' THEN 0 WHEN p.kind='refund' THEN -p.amount ELSE p.amount-p.fee END) AS net
    FROM public.payments AS p LEFT JOIN public.channel_dictionary AS ch ON ch.code=p.channel GROUP BY 1,2
), traffic AS (
    SELECT date_trunc('month',date)::date AS month, campaign_id, sum(visits)::bigint AS visits
    FROM public.traffic_daily GROUP BY 1,2
), activity AS (
    SELECT date_trunc('month',date)::date AS month, campaign_id, count(*) AS events, sum(registrations)::bigint AS registrations
    FROM public.crm_events GROUP BY 1,2
), campaign_months AS (
    SELECT month,campaign_id FROM receipts UNION SELECT month,campaign_id FROM traffic UNION SELECT month,campaign_id FROM activity
)
SELECT k.month, k.campaign_id, c.program, coalesce(c.campaign,k.campaign_id) AS campaign,
       coalesce(t.visits,0) AS visits, coalesce(r.donations,0) AS donations, coalesce(r.online_donations,0) AS online_donations,
       (coalesce(r.gross,0) / 100.0)::numeric(18,2) AS gross_rub, (coalesce(r.net,0) / 100.0)::numeric(18,2) AS net_rub,
       coalesce(a.events,0) AS events, coalesce(a.registrations,0) AS registrations
FROM campaign_months AS k
LEFT JOIN analytics.crm_campaigns AS c USING(campaign_id)
LEFT JOIN receipts AS r USING(month,campaign_id)
LEFT JOIN traffic AS t USING(month,campaign_id)
LEFT JOIN activity AS a USING(month,campaign_id);

CREATE OR REPLACE VIEW analytics.monthly_channels AS
SELECT date_trunc('month',payment_date)::date AS month, channel,
       count(*) FILTER (WHERE gross_rub>0) AS donations,
       sum(gross_rub)::numeric(18,2) AS gross_rub, sum(fee_rub)::numeric(18,2) AS fees_rub,
       sum(refund_rub)::numeric(18,2) AS refunds_rub, sum(net_rub)::numeric(18,2) AS net_rub
FROM analytics.payments
GROUP BY 1,2;
