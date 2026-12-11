"""Public contract for the PostgreSQL data catalogue, Power Query and browser."""

SOURCE_NAMES = {
    "payments": "Платёжный кабинет",
    "programs": "Реестр программ",
    "crm": "CRM фонда",
    "traffic": "Веб-аналитика",
}

SOURCE_DESCRIPTIONS = {
    "payments": {
        "format": "HTTP API · JSON",
        "transport": "HTTP API",
        "model": "Mixplat",
        "description": "Операции, комиссии, возвраты и статусы из учебного платёжного кабинета.",
    },
    "programs": {
        "format": "Файл · CSV",
        "transport": "Доставка файлов",
        "model": "Таблица программ",
        "description": "Документы расходов и отдельные подтверждения помощи из таблицы координатора.",
    },
    "crm": {
        "format": "HTTP API · JSON",
        "transport": "HTTP API",
        "model": "Битрикс24",
        "description": "Карточки сборов и активностей, направления работы и регистрации участников.",
    },
    "traffic": {
        "format": "Файл · TSV",
        "transport": "Доставка файлов",
        "model": "Яндекс Метрика",
        "description": "Визиты по дням и UTM-меткам кампаний из учебной веб-аналитики.",
    },
}


def _view(title, description, grain, keys, columns):
    return {
        "title": title,
        "description": description,
        "grain": grain,
        "keys": list(keys),
        "columns": [
            {"name": name, "label": label, "type": field_type}
            for name, label, field_type in columns
        ],
    }


CAMPAIGN = ("campaign", "Кампания", "text")
CAMPAIGN_ID = ("campaign_id", "Код кампании", "text")
PROGRAM = ("program", "Программа", "text")
MONTH = ("month", "Месяц", "date")
GROSS = ("gross_rub", "Пожертвовано, ₽", "decimal")
NET = ("net_rub", "Чистые поступления, ₽", "decimal")
DONATIONS = ("donations", "Число пожертвований", "integer")
FEE = ("fee_rub", "Комиссия, ₽", "decimal")
VISITS = ("visits", "Визиты", "integer")

CATALOG = {
    "payments": _view(
        "Платежи",
        "Операции и статусы платёжного кабинета. Сумма операции хранится положительной. Для отчёта о поступлениях суммируйте колонку «Чистые поступления, ₽».",
        "Одна платёжная операция или возврат",
        ["payment_id"],
        [
            ("payment_id", "Код операции", "text"),
            ("payment_date", "Дата операции", "date"),
            ("paid_time", "Время, МСК", "time"),
            ("donor_id", "Код донора", "text"),
            PROGRAM,
            CAMPAIGN_ID,
            CAMPAIGN,
            ("channel", "Канал", "text"),
            ("status", "Статус", "text"),
            ("operation_type", "Тип операции", "text"),
            ("recurring", "Регулярный платёж", "boolean"),
            ("amount_rub", "Сумма операции, ₽", "decimal"),
            GROSS,
            FEE,
            ("refund_rub", "Возврат, ₽", "decimal"),
            NET,
            ("original_payment_id", "Исходная операция", "text"),
        ],
    ),
    "expenses": _view(
        "Расходы",
        "Фактические оплаты по программам. Дата относится к оплате услуги.",
        "Один расход",
        ["expense_id"],
        [
            ("expense_id", "Код расхода", "text"),
            ("expense_date", "Дата оплаты", "date"),
            PROGRAM,
            ("category", "Статья расхода", "text"),
            ("amount_rub", "Расход, ₽", "decimal"),
        ],
    ),
    "aid": _view(
        "Подтверждённая помощь",
        "Полученные услуги по дате подтверждения. Код семьи позволяет считать уникальных получателей за любой период.",
        "Один факт получения помощи",
        ["aid_id"],
        [
            ("aid_id", "Код факта помощи", "text"),
            ("aid_date", "Дата получения", "date"),
            PROGRAM,
            ("family_id", "Код семьи", "text"),
            ("service", "Результат", "text"),
            ("expense_id", "Код расхода", "text"),
        ],
    ),
    "crm_campaigns": _view(
        "Кампании CRM",
        "Справочник сборов со стабильным кодом, который передаётся в платёжную систему и UTM-разметку.",
        "Одна кампания",
        ["campaign_id"],
        [
            CAMPAIGN_ID,
            CAMPAIGN,
            PROGRAM,
            ("owner", "Ответственная команда", "text"),
            ("start_date", "Дата начала", "date"),
        ],
    ),
    "crm_events": _view(
        "Активности CRM",
        "Мероприятия и коммуникации фонда. Число регистраций хранится отдельно от посещений сайта.",
        "Одна активность CRM",
        ["event_id"],
        [
            ("event_id", "Код активности", "text"),
            ("event_date", "Дата активности", "date"),
            CAMPAIGN_ID,
            CAMPAIGN,
            PROGRAM,
            ("event_type", "Вид активности", "text"),
            ("registrations", "Регистрации", "integer"),
        ],
    ),
    "traffic_daily": _view(
        "Посещаемость",
        "Дневные показатели веб-аналитики с UTM-кодом. Один человек может совершить несколько визитов.",
        "День и кампания",
        ["traffic_id"],
        [
            ("traffic_id", "Код записи", "text"),
            ("visit_date", "Дата визитов", "date"),
            CAMPAIGN_ID,
            CAMPAIGN,
            PROGRAM,
            VISITS,
        ],
    ),
    "monthly_finance": _view(
        "Финансы по месяцам",
        "Поступления, комиссии, возвраты, расходы и результаты программ. Уникальные семьи пересчитываются внутри каждого месяца.",
        "Один календарный месяц",
        ["month"],
        [
            MONTH,
            DONATIONS,
            GROSS,
            ("fees_rub", "Комиссии, ₽", "decimal"),
            ("refunds_rub", "Возвраты, ₽", "decimal"),
            NET,
            ("expenses_rub", "Расходы, ₽", "decimal"),
            ("families", "Семей получили помощь", "integer"),
            ("aid_facts", "Фактов помощи", "integer"),
        ],
    ),
    "monthly_channels": _view(
        "Поступления по месяцам и каналам",
        "Платежи, комиссии и возвраты агрегированы по календарному месяцу и каналу. Число пожертвований учитывает успешные оплаты.",
        "Месяц и канал поступления",
        ["month", "channel"],
        [
            MONTH,
            ("channel", "Канал", "text"),
            DONATIONS,
            GROSS,
            ("fees_rub", "Комиссии, ₽", "decimal"),
            ("refunds_rub", "Возвраты, ₽", "decimal"),
            NET,
        ],
    ),
    "campaign_performance": _view(
        "Кампании по месяцам",
        "Визиты, пожертвования и активности агрегированы раздельно перед объединением по месяцу и коду кампании. Онлайн-пожертвования включают каналы сайта, рассылок и социальных сетей.",
        "Месяц и кампания",
        ["month", "campaign_id"],
        [
            MONTH,
            CAMPAIGN_ID,
            PROGRAM,
            CAMPAIGN,
            VISITS,
            DONATIONS,
            ("online_donations", "Онлайн-пожертвования", "integer"),
            GROSS,
            NET,
            ("events", "Активности CRM", "integer"),
            ("registrations", "Регистрации", "integer"),
        ],
    ),
}
