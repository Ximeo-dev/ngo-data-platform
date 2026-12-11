#requires -Version 5.1
<#
.SYNOPSIS
Создаёт личную книгу в установленном Excel для Windows с тремя запросами Power Query к PostgreSQL.
.EXAMPLE
.\excel\Create-Workbook.ps1 -Open
.EXAMPLE
.\excel\Create-Workbook.ps1 -OutputPath "C:\Reports\Моя книга.xlsx" -PlatformUrl "http://127.0.0.1:8765"
.NOTES
Запустите Docker Compose и откройте платформу на этом компьютере. Требуется настольный Excel
с Power Query и доступным коннектором PostgreSQL. Выполните скрипт из PowerShell.
Скрипт читает запросы из каталога открытой платформы.
В новой книге нажмите «Данные → Обновить всё». При запросе проверки подлинности выберите
«База данных» и введите логин и пароль из «Как подключиться → Для Windows». Если учётные данные
уже сохранены в Excel, они применятся при обновлении. Новый файл можно передать коллеге.
#>
[CmdletBinding()]
param(
    [string]$OutputPath = (Join-Path (Get-Location) ('Рядом — рабочая книга {0:yyyyMMdd-HHmmss}.xlsx' -f (Get-Date))),
    [uri]$PlatformUrl = 'http://127.0.0.1:8765',
    [switch]$Open
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($env:OS -ne 'Windows_NT') {
    throw 'Для этого способа создания книги нужен Excel для Windows.'
}
if (-not $PlatformUrl.IsLoopback -or $PlatformUrl.Scheme -notin @('http','https')) {
    throw 'Укажите адрес платформы на этом компьютере, например http://127.0.0.1:8765.'
}
$destination = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
if ([IO.Path]::GetExtension($destination) -ine '.xlsx') {
    throw 'Выберите файл с расширением .xlsx.'
}
if ([IO.File]::Exists($destination) -or [IO.Directory]::Exists($destination)) {
    throw "Путь уже занят. Выберите новое имя с помощью -OutputPath: $destination"
}
$parent = [IO.Path]::GetDirectoryName($destination)
if (-not [IO.Directory]::Exists($parent)) {
    throw "Папка для новой книги не найдена: $parent"
}

# Use exactly the projected fields and Russian captions published in the platform's catalogue.
$views = @(
    @{ View = 'payments';             Table = 'FundPayments';  Sheet = 'Платежи' },
    @{ View = 'monthly_finance';      Table = 'FundMonthly';   Sheet = 'Финансы по месяцам' },
    @{ View = 'campaign_performance'; Table = 'FundCampaigns'; Sheet = 'Кампании' }
)
$baseUrl = $PlatformUrl.GetLeftPart([UriPartial]::Authority)
foreach ($view in $views) {
    $uri = '{0}/api/tables/{1}?format=m&mode=postgres' -f $baseUrl,$view.View
    $response = Invoke-RestMethod -Uri $uri -Method Get -UseBasicParsing -TimeoutSec 15 -MaximumRedirection 0
    $view.Formula = [string]$response.query
    if (-not $view.Formula.Contains('PostgreSQL.Database(')) {
        throw "Платформа не вернула запрос PostgreSQL для $($view.View)."
    }
}

# Save to a staging path. File.Move refuses to overwrite an existing destination, even
# if a colleague creates a same-named workbook while Excel is still building this one.
$stage = Join-Path $parent ('ryadom-build-' + [guid]::NewGuid().ToString('N') + '.xlsx')
$excel = $null
$book = $null
try {
    $excel = New-Object -ComObject Excel.Application
    $excel.Visible = $true
    $book = $excel.Workbooks.Add(-4167)  # xlWBATWorksheet: exactly one worksheet
    $personal = $book.Worksheets.Item(1)
    $personal.Name = 'Мои расчёты'

    foreach ($view in $views) {
        $sheet = $book.Worksheets.Add([Type]::Missing, $book.Worksheets.Item($book.Worksheets.Count))
        $sheet.Name = $view.Sheet
        $sheet.Activate()
        $null = $book.Queries.Add($view.Table, $view.Formula, ('analytics.' + $view.View))
        $connection = 'OLEDB;Provider=Microsoft.Mashup.OleDb.1;Data Source=$Workbook$;Location={0};Extended Properties=""' -f $view.Table
        $list = $sheet.ListObjects.Add(0, $connection, [Type]::Missing, 1, $sheet.Range('A1'))
        $list.Name = $view.Table
        $list.TableStyle = 'TableStyleMedium4'
        $query = $list.QueryTable
        $query.CommandType = 2  # xlCmdSql
        $query.CommandText = 'SELECT * FROM [{0}]' -f $view.Table
        $query.BackgroundQuery = $false
        $query.PreserveFormatting = $true
        $query.AdjustColumnWidth = $true
        $query.RefreshOnFileOpen = $false
        $query.WorkbookConnection.RefreshWithRefreshAll = $true
    }

    $personal.Activate()
    $personal.Range('B2').Value2 = 'Результаты кампании'
    $personal.Range('B2').Font.Size = 18
    $personal.Range('B2').Font.Bold = $true
    $personal.Range('B4').Value2 = 'Выберите первое число месяца и код кампании.'
    $personal.Range('B5').Value2 = 'Месяц'
    $personal.Range('C5').Formula = '=DATE(2026,9,1)'
    $personal.Range('C5').NumberFormat = 'mmmm yyyy'
    $personal.Range('B6').Value2 = 'Код кампании'
    $personal.Range('C6').Value2 = 'medicine-1'
    $personal.Range('B9').Value2 = 'Визиты'
    $personal.Range('B10').Value2 = 'Онлайн-пожертвования'
    $personal.Range('B11').Value2 = 'Пожертвований на 100 визитов'

    # Before the first refresh the query tables have no headers. INDIRECT resolves the final
    # native table headers only after Excel loads the first result and resizes each table.
    foreach ($field in @(@{ Cell = 'C9'; Header = 'Визиты' }, @{ Cell = 'C10'; Header = 'Онлайн-пожертвования' })) {
        $formula = '=IFERROR(SUMIFS(INDIRECT("FundCampaigns[{0}]"),INDIRECT("FundCampaigns[Месяц]"),$C$5,INDIRECT("FundCampaigns[Код кампании]"),$C$6),"")' -f $field.Header
        $personal.Range($field.Cell).Formula = $formula
    }
    $personal.Range('C11').Formula = '=IFERROR(100*C10/C9,"")'
    $personal.Range('C11').NumberFormat = '0.00'
    $personal.Range('B14').Value2 = 'Получить строки: Данные → Обновить всё.'
    $personal.Range('B15').Value2 = 'Свои формулы и сводные таблицы добавляйте на отдельные листы.'
    $personal.Columns.Item(1).ColumnWidth = 3
    $personal.Columns.Item(2).ColumnWidth = 55
    $personal.Columns.Item(3).ColumnWidth = 20
    $personal.Range('B8:C8').Interior.Color = 6732339
    $personal.Range('B11:C11').Font.Bold = $true

    $book.SaveAs($stage, 51)  # xlOpenXMLWorkbook, macro-free
    $book.Close($false)
    $book = $null
    [IO.File]::Move($stage, $destination)
} finally {
    try {
        if ($null -ne $book) { $book.Close($false) }
    } finally {
        if ($null -ne $excel) { $excel.Quit() }
        if ([IO.File]::Exists($stage)) { [IO.File]::Delete($stage) }
    }
}

Write-Output "Рабочая книга: $destination"
if ($Open) { Invoke-Item -LiteralPath $destination }
