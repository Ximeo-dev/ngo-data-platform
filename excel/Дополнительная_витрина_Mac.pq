// Адрес службы можно также указать в мастере «Получить данные → OData».
let
    Source = OData.Feed("http://127.0.0.1:8765/odata/traffic_daily", null,
        [Implementation="2.0", ODataVersion=4, EnableBatch=false])
in
    Source
