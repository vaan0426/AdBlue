# Изгражда регистър карта -> МПС -> фирма от експортите на старата система.
# Само чете входните CSV; пише в ..\data\
param(
  [string[]]$Inputs = @("$env:USERPROFILE\Downloads\Export_adblue-6-10.csv", "$env:USERPROFILE\Downloads\Export_adblue-7-10.csv"),
  [string]$OutDir = (Join-Path $PSScriptRoot '..\data')
)
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force $OutDir | Out-Null

# Кирилица -> латиница за буквите, допустими в БГ рег. номера
$map = @{ [char]'А'='A'; [char]'В'='B'; [char]'Е'='E'; [char]'К'='K'; [char]'М'='M'; [char]'Н'='H'; [char]'О'='O'; [char]'Р'='P'; [char]'С'='C'; [char]'Т'='T'; [char]'У'='Y'; [char]'Х'='X' }
function Norm-Reg([string]$s) {
  $s = ($s -replace '[\s\-]', '').ToUpperInvariant()
  -join ($s.ToCharArray() | ForEach-Object { if ($map.ContainsKey($_)) { $map[$_] } else { $_ } })
}

$raw = foreach ($f in $Inputs) { Import-Csv $f -Delimiter ';' -Encoding UTF8 | ForEach-Object { $_ | Add-Member -NotePropertyName src -NotePropertyValue (Split-Path $f -Leaf) -PassThru } }

$good = New-Object System.Collections.Generic.List[object]
$bad  = New-Object System.Collections.Generic.List[object]
$seen = @{}
foreach ($r in $raw) {
  $ts = $r.'Дата/час'; $card = "$($r.'Карта')".Trim(); $fixed = $null
  # Стар запис със слепен рег. номер пред номера на картата, напр. CB9494TO0001234567
  if ($card -match '^[A-Za-zА-Яа-я0-9]+?(\d{10})$' -and $card -notmatch '^\d{10}$') { $fixed = $card; $card = $Matches[1] }
  $reason = $null
  if ($ts -notmatch '^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$') { $reason = 'служебен ред / няма дата' }
  elseif ($card -notmatch '^\d{10}$') { $reason = "невалиден номер на карта ($card)" }
  if ($reason) { $bad.Add([pscustomobject]@{ src=$r.src; reason=$reason; date=$ts; card=$card; reg=$r.'Машина'; qty=$r.'Количество'; company=$r.'Фирма' }); continue }
  $key = "$ts|$card|$($r.'Количество')"
  if ($seen[$key]) { continue }; $seen[$key] = 1
  $good.Add([pscustomobject]@{
    ts = [datetime]::ParseExact($ts, 'yyyy-MM-dd HH:mm:ss', $null)
    card = $card; reg_raw = "$($r.'Машина')".Trim(); reg = Norm-Reg $r.'Машина'
    company = "$($r.'Фирма')".Trim(); site = "$($r.'Обект')".Trim()
    qty = [double]::Parse($r.'Количество', [Globalization.CultureInfo]::InvariantCulture)
    legacy_card = $fixed
  })
}

$registry = $good | Group-Object card | ForEach-Object {
  $g = @($_.Group | Sort-Object ts)
  $last = $g[-1]
  $legacy = @($g.legacy_card | Where-Object { $_ } | Sort-Object -Unique)
  $regs = @($g.reg | Where-Object { $_ } | Sort-Object -Unique)
  $comps = @($g.company | Where-Object { $_ } | Sort-Object -Unique)
  $flags = @()
  if ($regs.Count -gt 1) { $flags += 'няколко МПС' }
  if ($comps.Count -gt 1) { $flags += 'няколко фирми' }
  if (-not $last.reg) { $flags += 'без МПС' }
  if (-not $last.company) { $flags += 'без фирма' }
  if (($g | Where-Object { $_.reg_raw -cmatch '[А-Яа-я]' })) { $flags += 'кирилица в рег. номер' }
  if ($legacy.Count) { $flags += "поправен номер (в старата база: $($legacy -join ', '))" }
  [pscustomobject]@{
    card_number = $_.Name
    card_uid_hex = ('{0:X8}' -f [uint32]$_.Name)
    registration = $last.reg
    company = $last.company
    all_registrations = $regs -join ', '
    all_companies = $comps -join ', '
    first_seen = $g[0].ts.ToString('yyyy-MM-dd HH:mm:ss')
    last_seen = $last.ts.ToString('yyyy-MM-dd HH:mm:ss')
    fills = $g.Count
    zero_fills = @($g | Where-Object { $_.qty -eq 0 }).Count
    liters = [math]::Round(($g | Measure-Object qty -Sum).Sum, 3)
    flags = $flags -join '; '
  }
} | Sort-Object company, registration

$regConflicts = $registry | Where-Object registration | Group-Object registration | Where-Object Count -gt 1 | ForEach-Object { $_.Group }

$enc = New-Object System.Text.UTF8Encoding($true)  # с BOM, за да се отваря правилно в Excel
function Save($obj, $name) { $p = Join-Path $OutDir $name; [IO.File]::WriteAllLines($p, [string[]]($obj | ConvertTo-Csv -NoTypeInformation -Delimiter ';'), $enc); $p }
Save $registry 'cards_registry.csv' | Out-Null
Save $bad 'import_rejected_rows.csv' | Out-Null
Save $regConflicts 'vehicles_with_multiple_cards.csv' | Out-Null
[IO.File]::WriteAllText((Join-Path $OutDir 'cards_registry.json'), ($registry | ConvertTo-Json -Depth 3), $enc)

"Входни редове:            $($raw.Count)"
"Валидни зареждания:       $($good.Count)"
"Отхвърлени редове:        $($bad.Count)"
"Карти в регистъра:        $($registry.Count)"
"МПС с повече от 1 карта:  $(@($regConflicts | Select-Object -ExpandProperty registration -Unique).Count)"
"Карти с флагове:          $(@($registry | Where-Object flags).Count)"
"--- по фирми:"; $registry | Group-Object company | ForEach-Object { "  {0,-25} {1}" -f $(if ($_.Name) { $_.Name } else { '(празно)' }), $_.Count }
"--- флагове:"; $registry | Where-Object flags | Group-Object flags | ForEach-Object { "  {0,-40} {1}" -f $_.Name, $_.Count }
