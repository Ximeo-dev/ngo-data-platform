// В Excel для Windows вставьте выражение в расширенный редактор пустого запроса.
// Укажите имя нужного представления из каталога платформы.
let
    ViewName = "traffic_daily",
    Database = PostgreSQL.Database("127.0.0.1:55432", "ryadom", [CreateNavigationProperties=false]),
    Result = Database{[Schema="analytics", Item=ViewName]}[Data]
in
    Result
