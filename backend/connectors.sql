-- Source-native documents are kept outside the warehouse; these tables hold published business records.
CREATE TABLE IF NOT EXISTS program_dictionary (
    code text PRIMARY KEY,
    label text NOT NULL
);
INSERT INTO program_dictionary(code, label) VALUES
    ('medicine','Доступное лечение'), ('travel','Дорога к помощи'), ('family','Поддержка семей')
ON CONFLICT (code) DO UPDATE SET label = EXCLUDED.label;

CREATE TABLE IF NOT EXISTS channel_dictionary (
    code text PRIMARY KEY,
    label text NOT NULL,
    online boolean NOT NULL
);
INSERT INTO channel_dictionary(code, label, online) VALUES
    ('website','Сайт фонда',true), ('email','Рассылка',true), ('social','Социальные сети',true),
    ('partners','Партнёры',false), ('events','Мероприятия',false)
ON CONFLICT (code) DO UPDATE SET label = EXCLUDED.label, online = EXCLUDED.online;

CREATE TABLE IF NOT EXISTS crm_campaigns (
    id text PRIMARY KEY,
    program text NOT NULL REFERENCES program_dictionary(code),
    campaign text NOT NULL,
    owner text NOT NULL,
    start_date date NOT NULL
);
CREATE TABLE IF NOT EXISTS crm_events (
    id text PRIMARY KEY,
    date date NOT NULL,
    campaign_id text NOT NULL REFERENCES crm_campaigns(id),
    event_type text NOT NULL,
    registrations bigint NOT NULL CHECK (registrations >= 0)
);
-- Traffic and payments can arrive before CRM registers an otherwise valid UTM campaign.
CREATE TABLE IF NOT EXISTS traffic_daily (
    id text PRIMARY KEY,
    date date NOT NULL,
    campaign_id text NOT NULL,
    visits bigint NOT NULL CHECK (visits >= 0),
    UNIQUE(date, campaign_id)
);
