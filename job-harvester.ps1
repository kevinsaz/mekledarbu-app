[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet("init", "run", "watch", "list", "export")]
    [string]$Command = "run",
    [string]$Config = "config/appsettings.json",
    [ValidateSet("publishedAt", "title", "city", "salaryMin", "salaryMax", "company", "createdAt")]
    [string]$SortBy = "publishedAt",
    [switch]$Descending,
    [string]$TitleContains,
    [string]$CityContains,
    [int]$MinSalary = 0,
    [int]$Top = 30,
    [ValidateSet("csv", "json")]
    [string]$Format = "csv",
    [string]$Output = "",
    [int]$IntervalMinutes = 60
)

$ErrorActionPreference = "Stop"

function Clean([object]$v) {
    if ($null -eq $v) { return $null }
    $t = ([string]$v).Trim()
    if ([string]::IsNullOrWhiteSpace($t)) { return $null }
    return $t
}

function Prop([object]$o, [string]$n) {
    if ($null -eq $o -or [string]::IsNullOrWhiteSpace($n)) { return $null }
    if ($o -is [System.Collections.IDictionary]) {
        if ($o.Contains($n)) { return $o[$n] }
        return $null
    }
    $p = $o.PSObject.Properties[$n]
    if ($null -eq $p) { return $null }
    return $p.Value
}

function Resolve-AppPath([string]$base, [string]$candidate) {
    $p = Clean $candidate
    if ($null -eq $p) { throw "Empty path." }
    if ([System.IO.Path]::IsPathRooted($p)) { return [System.IO.Path]::GetFullPath($p) }
    return [System.IO.Path]::GetFullPath((Join-Path -Path $base -ChildPath $p))
}

function Ensure-Parent([string]$file) {
    $dir = Split-Path -Parent $file
    if (-not [string]::IsNullOrWhiteSpace($dir) -and -not (Test-Path -LiteralPath $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
}

function Ensure-JsonArrayFile([string]$file) {
    Ensure-Parent $file
    if (-not (Test-Path -LiteralPath $file)) { Set-Content -LiteralPath $file -Value "[]" -Encoding UTF8 }
}

function Read-JsonArray([string]$file) {
    if (-not (Test-Path -LiteralPath $file)) { return @() }
    $raw = Get-Content -LiteralPath $file -Raw
    if ([string]::IsNullOrWhiteSpace($raw)) { return @() }
    try { $d = $raw | ConvertFrom-Json } catch { return @() }
    if ($null -eq $d) { return @() }
    if ($d -is [string]) { return @($d) }
    if ($d -is [System.Collections.IEnumerable]) { return @($d) }
    return @($d)
}

function Write-JsonArray([string]$file, [array]$arr) {
    Ensure-Parent $file
    $json = @($arr) | ConvertTo-Json -Depth 100
    Set-Content -LiteralPath $file -Value $json -Encoding UTF8
}

function Log-Error([string]$logFile, [string]$stage, [string]$message) {
    Ensure-Parent $logFile
    $s = if ([string]::IsNullOrWhiteSpace($stage)) { "unknown" } else { $stage.Trim() }
    $m = if ([string]::IsNullOrWhiteSpace($message)) { "No message." } else { ($message -replace "`r|`n", " ").Trim() }
    Add-Content -LiteralPath $logFile -Value ("{0} | {1} | {2}" -f (Get-Date).ToString("o"), $s, $m) -Encoding UTF8
}

function Hash([string]$text) {
    $b = [System.Text.Encoding]::UTF8.GetBytes((if ($null -eq $text) { "" } else { $text }))
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { return ($sha.ComputeHash($b) | ForEach-Object { $_.ToString("x2") }) -join "" } finally { $sha.Dispose() }
}

function Deep([object]$obj, [string]$path) {
    if ($null -eq $obj) { return $null }
    $p = Clean $path
    if ($null -eq $p) { return $obj }
    $cur = $obj
    foreach ($seg in $p.Split(".")) {
        if ($null -eq $cur) { return $null }
        $name = $seg; $idx = $null
        if ($seg -match "^(?<n>[^\[]+)\[(?<i>\d+)\]$") { $name = $Matches.n; $idx = [int]$Matches.i }
        if ($cur -is [System.Collections.IDictionary]) {
            if (-not $cur.Contains($name)) { return $null }
            $cur = $cur[$name]
        } else {
            $prop = $cur.PSObject.Properties[$name]
            if ($null -eq $prop) { return $null }
            $cur = $prop.Value
        }
        if ($null -ne $idx) {
            if ($cur -is [System.Collections.IList] -and $idx -lt $cur.Count) { $cur = $cur[$idx] } else { return $null }
        }
    }
    return $cur
}

function IsoDate([object]$v) {
    $t = Clean $v
    if ($null -eq $t) { return $null }
    try { return ([datetime]::Parse($t)).ToString("o") } catch { return $t }
}

function AbsUrl([string]$base, [string]$url) {
    $u = Clean $url
    if ($null -eq $u) { return $null }
    $abs = $null
    if ([System.Uri]::TryCreate($u, [System.UriKind]::Absolute, [ref]$abs)) { return $abs.AbsoluteUri }
    $b = Clean $base
    if ($null -eq $b) { return $u }
    try { return ([System.Uri]::new([System.Uri]$b, $u)).AbsoluteUri } catch { return $u }
}

function SalaryBounds([object]$minValue, [object]$maxValue, [string]$salaryText) {
    $min = $null; $max = $null
    if ($null -ne $minValue -and -not [string]::IsNullOrWhiteSpace([string]$minValue)) { try { $min = [int][math]::Round([double]$minValue) } catch { } }
    if ($null -ne $maxValue -and -not [string]::IsNullOrWhiteSpace([string]$maxValue)) { try { $max = [int][math]::Round([double]$maxValue) } catch { } }

    $text = Clean $salaryText
    if ($null -eq $min -and $null -eq $max -and $null -ne $text) {
        $nums = @()
        foreach ($m in [regex]::Matches($text, "\d[\d\s,.]{1,}")) {
            $c = ($m.Value -replace "[^\d,\.]", "") -replace "\s", ""
            if ($c.Contains(",") -and -not $c.Contains(".")) { $c = $c -replace ",", "." }
            try {
                $n = [double]$c
                if ($n -gt 0) { $nums += [int][math]::Round($n) }
            }
            catch { }
        }
        if ($nums.Count -ge 1) { $min = $nums[0] }
        if ($nums.Count -ge 2) { $max = $nums[1] }
    }

    if ($null -ne $min -and $null -eq $max) { $max = $min }
    if ($null -ne $max -and $null -eq $min) { $min = $max }

    return [pscustomobject]@{ min = $min; max = $max }
}

function DedupKey([object]$job) {
    $id = Clean (Prop $job "id")
    if ($null -ne $id) { return "id:$id" }
    $url = Clean (Prop $job "url")
    if ($null -ne $url) { return "url:$url" }
    $title = Clean (Prop $job "title")
    $company = Clean (Prop $job "company")
    $source = Clean (Prop $job "source")
    if ($null -eq $title -and $null -eq $company) { return $null }
    return "hash:{0}" -f (Hash "$title|$company|$source")
}

function Match-Criteria([object]$job, [object]$criteria) {
    if ($null -eq $criteria) { return $true }

    $keywords = @((Prop $criteria "keywordsAny"))
    if ($keywords.Count -gt 0 -and -not [string]::IsNullOrWhiteSpace([string]$keywords[0])) {
        $area = (@(Clean (Prop $job "title"), Clean (Prop $job "company"), Clean (Prop $job "description")) -join " ").ToLowerInvariant()
        $ok = $false
        foreach ($k in $keywords) {
            $kw = Clean $k
            if ($null -ne $kw -and $area.Contains($kw.ToLowerInvariant())) { $ok = $true; break }
        }
        if (-not $ok) { return $false }
    }

    $cities = @((Prop $criteria "citiesAny"))
    if ($cities.Count -gt 0 -and -not [string]::IsNullOrWhiteSpace([string]$cities[0])) {
        $jobCity = Clean (Prop $job "city")
        if ($null -eq $jobCity) { return $false }
        $ok = $false
        foreach ($c in $cities) {
            $cc = Clean $c
            if ($null -ne $cc -and $jobCity.ToLowerInvariant().Contains($cc.ToLowerInvariant())) { $ok = $true; break }
        }
        if (-not $ok) { return $false }
    }

    $need = Prop $criteria "salaryMin"
    if ($null -ne $need -and -not [string]::IsNullOrWhiteSpace([string]$need)) {
        try { $minNeed = [int][math]::Round([double]$need) } catch { $minNeed = 0 }
        if ($minNeed -gt 0) {
            $cmp = 0
            $mx = Prop $job "salaryMax"
            $mn = Prop $job "salaryMin"
            if ($null -ne $mx -and -not [string]::IsNullOrWhiteSpace([string]$mx)) { $cmp = [int]$mx }
            elseif ($null -ne $mn -and -not [string]::IsNullOrWhiteSpace([string]$mn)) { $cmp = [int]$mn }
            if ($cmp -lt $minNeed) { return $false }
        }
    }

    return $true
}

function Normalize-Job([object]$raw, [string]$sourceName, [string]$sourceUrl) {
    $title = Clean (Prop $raw "title")
    $company = Clean (Prop $raw "company")
    $city = Clean (Prop $raw "city")
    $salaryText = Clean (Prop $raw "salaryText")
    $description = Clean (Prop $raw "description")
    $url = AbsUrl $sourceUrl (Clean (Prop $raw "url"))
    if ($null -eq $title -and $null -eq $url) { return $null }

    $bounds = SalaryBounds (Prop $raw "salaryMin") (Prop $raw "salaryMax") $salaryText
    $publishedAt = IsoDate (Prop $raw "publishedAt")
    $id = Clean (Prop $raw "id")
    if ($null -eq $id) { $id = Hash "$title|$company|$url|$sourceName" }

    $now = (Get-Date).ToString("o")
    return [pscustomobject]([ordered]@{
            id          = $id
            source      = $sourceName
            title       = $title
            company     = $company
            city        = $city
            salaryText  = $salaryText
            salaryMin   = $bounds.min
            salaryMax   = $bounds.max
            url         = $url
            publishedAt = $publishedAt
            description = $description
            createdAt   = $now
            lastSeenAt  = $now
        })
}

function Merge-Jobs([array]$existingJobs, [array]$incomingJobs) {
    $items = @($existingJobs)
    $index = @{}
    for ($i = 0; $i -lt $items.Count; $i++) {
        $k = DedupKey $items[$i]
        if (-not [string]::IsNullOrWhiteSpace($k) -and -not $index.ContainsKey($k)) { $index[$k] = $i }
    }

    $added = 0; $updated = 0
    foreach ($incoming in @($incomingJobs)) {
        $k = DedupKey $incoming
        if ([string]::IsNullOrWhiteSpace($k)) { continue }
        if ($index.ContainsKey($k)) {
            $i = [int]$index[$k]
            $old = $items[$i]
            $copy = [ordered]@{}
            foreach ($p in $incoming.PSObject.Properties) { $copy[$p.Name] = $p.Value }
            $oldCreated = Clean (Prop $old "createdAt")
            if ($null -ne $oldCreated) { $copy["createdAt"] = $oldCreated }
            $items[$i] = [pscustomobject]$copy
            $updated++
        } else {
            $items += $incoming
            $index[$k] = $items.Count - 1
            $added++
        }
    }

    $sorted = @($items | Sort-Object -Property @{ Expression = { Clean (Prop $_ "publishedAt") }; Descending = $true })
    return [pscustomobject]@{ jobs = $sorted; added = $added; updated = $updated; total = $sorted.Count }
}

function RegexOptions([string]$value) {
    $default = [System.Text.RegularExpressions.RegexOptions]::IgnoreCase -bor [System.Text.RegularExpressions.RegexOptions]::Singleline
    $v = Clean $value
    if ($null -eq $v) { return $default }
    $o = 0
    foreach ($token in $v.Split(",")) {
        $name = $token.Trim()
        if ([string]::IsNullOrWhiteSpace($name)) { continue }
        try { $o = $o -bor ([System.Enum]::Parse([System.Text.RegularExpressions.RegexOptions], $name, $true)) } catch { }
    }
    if ($o -eq 0) { return $default }
    return $o
}

function Parse-JsonApi([string]$content, [object]$source) {
    $payload = $content | ConvertFrom-Json
    $path = Clean (Prop $source "itemsPath")
    $items = if ($null -eq $path) { $payload } else { Deep $payload $path }
    if ($null -eq $items) { return @() }
    if ($items -is [string] -or $items -isnot [System.Collections.IEnumerable]) { $items = @($items) } else { $items = @($items) }

    $fieldMap = Prop $source "fieldMap"
    $out = @()
    foreach ($item in $items) {
        $mapped = [ordered]@{}
        if ($null -ne $fieldMap) {
            foreach ($mp in $fieldMap.PSObject.Properties) { $mapped[$mp.Name] = Deep $item ([string]$mp.Value) }
        } else {
            foreach ($n in @("id", "title", "company", "city", "salaryText", "salaryMin", "salaryMax", "url", "publishedAt", "description")) {
                $mapped[$n] = Prop $item $n
            }
        }
        $out += [pscustomobject]$mapped
    }
    return $out
}

function Parse-HtmlRegex([string]$content, [object]$source) {
    $pattern = Clean (Prop $source "itemPattern")
    if ($null -eq $pattern) { throw "Source type 'html_regex' requires itemPattern." }
    $options = RegexOptions (Clean (Prop $source "regexOptions"))
    $matches = [regex]::Matches($content, $pattern, $options)
    $fields = @("id", "title", "company", "city", "salaryText", "salaryMin", "salaryMax", "url", "publishedAt", "description")
    $out = @()
    foreach ($m in $matches) {
        $mapped = [ordered]@{}
        foreach ($f in $fields) {
            if ($m.Groups[$f] -and $m.Groups[$f].Success) { $mapped[$f] = $m.Groups[$f].Value } else { $mapped[$f] = $null }
        }
        $out += [pscustomobject]$mapped
    }
    return $out
}

function Read-Config([string]$configPath) {
    if (-not (Test-Path -LiteralPath $configPath)) { throw "Config file not found: $configPath. Run '.\job-harvester.ps1 init' first." }
    $raw = Get-Content -LiteralPath $configPath -Raw
    if ([string]::IsNullOrWhiteSpace($raw)) { throw "Config file is empty: $configPath" }
    $cfg = $raw | ConvertFrom-Json
    $sources = @((Prop $cfg "sources"))
    if ($sources.Count -eq 0) { throw "Add at least one source in config." }
    return $cfg
}

function Config-Context([string]$configPath) {
    $root = Split-Path -Parent $PSCommandPath
    $cfgPath = Resolve-AppPath $root $configPath
    $cfg = Read-Config $cfgPath
    $cfgDir = Split-Path -Parent $cfgPath
    $storage = Prop $cfg "storage"
    $jobsRel = Clean (Prop $storage "jobsFile"); if ($null -eq $jobsRel) { $jobsRel = "data/jobs.json" }
    $runsRel = Clean (Prop $storage "runLogFile"); if ($null -eq $runsRel) { $runsRel = "data/runs.json" }
    $errsRel = Clean (Prop $storage "errorLogFile"); if ($null -eq $errsRel) { $errsRel = "logs/errors.log" }
    return [pscustomobject]@{
        root        = $root
        config      = $cfg
        configPath  = $cfgPath
        configDir   = $cfgDir
        jobsFile    = Resolve-AppPath $root $jobsRel
        runLogFile  = Resolve-AppPath $root $runsRel
        errorLogFile = Resolve-AppPath $root $errsRel
    }
}

function Fetch-SourceContent([object]$source) {
    $url = Clean (Prop $source "url")
    if ($null -eq $url) { throw "Source URL is missing." }
    $method = Clean (Prop $source "method"); if ($null -eq $method) { $method = "GET" }
    $headersObj = Prop $source "headers"
    $headers = @{}
    if ($null -ne $headersObj) { foreach ($p in $headersObj.PSObject.Properties) { $headers[$p.Name] = [string]$p.Value } }
    if (-not $headers.ContainsKey("User-Agent")) { $headers["User-Agent"] = "JobHarvester/1.0 (PowerShell)" }
    $resp = Invoke-WebRequest -Uri $url -Method $method -Headers $headers -TimeoutSec 60
    return $resp.Content
}

function Invoke-Harvest([string]$configPath) {
    $ctx = Config-Context $configPath
    Ensure-JsonArrayFile $ctx.jobsFile
    Ensure-JsonArrayFile $ctx.runLogFile
    Ensure-Parent $ctx.errorLogFile
    if (-not (Test-Path -LiteralPath $ctx.errorLogFile)) { Set-Content -LiteralPath $ctx.errorLogFile -Value "" -Encoding UTF8 }

    $existing = Read-JsonArray $ctx.jobsFile
    $incoming = @()
    $sourceReports = @()
    $totalFetched = 0; $totalMatched = 0; $errors = 0
    $started = Get-Date

    foreach ($source in @((Prop $ctx.config "sources"))) {
        $name = Clean (Prop $source "name"); if ($null -eq $name) { $name = "unnamed-source" }
        $type = Clean (Prop $source "type"); if ($null -eq $type) { $type = "json_api" }
        $srcStart = Get-Date; $fetched = 0; $matched = 0
        try {
            $content = Fetch-SourceContent $source
            switch ($type.ToLowerInvariant()) {
                "json_api" { $rows = Parse-JsonApi $content $source; break }
                "html_regex" { $rows = Parse-HtmlRegex $content $source; break }
                default { throw "Unsupported source type: $type" }
            }
            foreach ($row in $rows) {
                $job = Normalize-Job $row $name (Clean (Prop $source "url"))
                if ($null -eq $job) { continue }
                $fetched++
                if (Match-Criteria $job (Prop $ctx.config "filters")) { $incoming += $job; $matched++ }
            }
            $sourceReports += [pscustomobject]@{
                name = $name; type = $type; fetched = $fetched; matched = $matched; status = "ok"; durationSeconds = [math]::Round(((Get-Date) - $srcStart).TotalSeconds, 2)
            }
        }
        catch {
            $errors++
            $msg = $_.Exception.Message
            Log-Error $ctx.errorLogFile "source:$name" $msg
            $sourceReports += [pscustomobject]@{
                name = $name; type = $type; fetched = 0; matched = 0; status = "error"; durationSeconds = [math]::Round(((Get-Date) - $srcStart).TotalSeconds, 2); errorMessage = $msg
            }
        }
        $totalFetched += $fetched
        $totalMatched += $matched
    }

    $merged = Merge-Jobs $existing $incoming
    Write-JsonArray $ctx.jobsFile $merged.jobs

    $run = [pscustomobject]@{
        timestamp = (Get-Date).ToString("o")
        fetched = $totalFetched
        matched = $totalMatched
        added = $merged.added
        updated = $merged.updated
        totalStored = $merged.total
        errors = $errors
        durationSecond = [math]::Round(((Get-Date) - $started).TotalSeconds, 2)
        sourceReports = $sourceReports
    }

    $runs = Read-JsonArray $ctx.runLogFile
    $runs += $run
    if ($runs.Count -gt 300) { $runs = @($runs | Select-Object -Last 300) }
    Write-JsonArray $ctx.runLogFile $runs
    return $run
}

function Filter-Jobs([array]$jobs, [string]$titleContains, [string]$cityContains, [int]$minSalary) {
    $t = Clean $titleContains
    $c = Clean $cityContains
    $out = @()
    foreach ($j in @($jobs)) {
        $ok = $true
        if ($null -ne $t) {
            $jt = Clean (Prop $j "title")
            if ($null -eq $jt -or -not $jt.ToLowerInvariant().Contains($t.ToLowerInvariant())) { $ok = $false }
        }
        if ($ok -and $null -ne $c) {
            $jc = Clean (Prop $j "city")
            if ($null -eq $jc -or -not $jc.ToLowerInvariant().Contains($c.ToLowerInvariant())) { $ok = $false }
        }
        if ($ok -and $minSalary -gt 0) {
            $mx = Prop $j "salaryMax"
            $mn = Prop $j "salaryMin"
            $cmp = 0
            if ($null -ne $mx -and -not [string]::IsNullOrWhiteSpace([string]$mx)) { $cmp = [int]$mx }
            elseif ($null -ne $mn -and -not [string]::IsNullOrWhiteSpace([string]$mn)) { $cmp = [int]$mn }
            if ($cmp -lt $minSalary) { $ok = $false }
        }
        if ($ok) { $out += $j }
    }
    return $out
}

function Sort-Jobs([array]$jobs, [string]$sortBy, [bool]$descending) {
    if ($sortBy -eq "publishedAt" -or $sortBy -eq "createdAt") {
        return @($jobs | Sort-Object -Property @{ Expression = { Clean (Prop $_ $sortBy) }; Descending = $descending })
    }
    return @($jobs | Sort-Object -Property @{ Expression = { Prop $_ $sortBy }; Descending = $descending })
}

function Show-List([string]$configPath, [string]$sortBy, [bool]$descending, [string]$titleContains, [string]$cityContains, [int]$minSalary, [int]$top) {
    $ctx = Config-Context $configPath
    Ensure-JsonArrayFile $ctx.jobsFile
    $jobs = Read-JsonArray $ctx.jobsFile
    $jobs = @(Filter-Jobs $jobs $titleContains $cityContains $minSalary)
    $jobs = @(Sort-Jobs $jobs $sortBy $descending)
    if ($jobs.Count -eq 0) { Write-Host "No matching jobs found."; return }
    if ($top -le 0) { $top = $jobs.Count }
    $view = @($jobs | Select-Object -First $top | Select-Object title, company, city, salaryText, salaryMin, salaryMax, publishedAt, url)
    $view | Format-Table -Wrap -AutoSize
    Write-Host ""
    Write-Host ("Displayed {0} of {1} jobs." -f $view.Count, $jobs.Count)
}

function Export-Data([string]$configPath, [string]$format, [string]$output, [string]$sortBy, [bool]$descending, [string]$titleContains, [string]$cityContains, [int]$minSalary) {
    $ctx = Config-Context $configPath
    Ensure-JsonArrayFile $ctx.jobsFile
    $jobs = Read-JsonArray $ctx.jobsFile
    $jobs = @(Filter-Jobs $jobs $titleContains $cityContains $minSalary)
    $jobs = @(Sort-Jobs $jobs $sortBy $descending)
    if ($jobs.Count -eq 0) { Write-Host "No jobs to export."; return }

    $out = Clean $output
    if ($null -eq $out) {
        $ts = Get-Date -Format "yyyyMMdd-HHmmss"
        if ($format -eq "csv") { $out = "exports/jobs-$ts.csv" } else { $out = "exports/jobs-$ts.json" }
    }
    $outPath = Resolve-AppPath $ctx.root $out
    Ensure-Parent $outPath
    if ($format -eq "csv") { $jobs | Export-Csv -LiteralPath $outPath -NoTypeInformation -Encoding UTF8 }
    else { Set-Content -LiteralPath $outPath -Value ((@($jobs) | ConvertTo-Json -Depth 100)) -Encoding UTF8 }
    Write-Host "Export completed: $outPath"
}

function Init-Workspace([string]$configPath) {
    $root = Split-Path -Parent $PSCommandPath
    $cfgPath = Resolve-AppPath $root $configPath
    $cfgDir = Split-Path -Parent $cfgPath
    $sample = Join-Path -Path $root -ChildPath "config/appsettings.sample.json"

    foreach ($d in @((Join-Path $root "config"), (Join-Path $root "data"), (Join-Path $root "logs"), (Join-Path $root "exports"))) {
        if (-not (Test-Path -LiteralPath $d)) { New-Item -ItemType Directory -Path $d -Force | Out-Null }
    }

    if (-not (Test-Path -LiteralPath $cfgPath)) {
        if (Test-Path -LiteralPath $sample) { Copy-Item -LiteralPath $sample -Destination $cfgPath }
        else {
            Set-Content -LiteralPath $cfgPath -Encoding UTF8 -Value @'
{
  "storage": {
    "jobsFile": "data/jobs.json",
    "runLogFile": "data/runs.json",
    "errorLogFile": "logs/errors.log"
  },
  "filters": {
    "keywordsAny": [
      "junior"
    ],
    "citiesAny": [
      "Riga",
      "Remote"
    ],
    "salaryMin": 0
  },
  "sources": []
}
'@
        }
        Write-Host "Created configuration: $cfgPath"
    } else {
        Write-Host "Configuration already exists: $cfgPath"
    }

    Ensure-JsonArrayFile (Resolve-AppPath $root "data/jobs.json")
    Ensure-JsonArrayFile (Resolve-AppPath $root "data/runs.json")
    $err = Resolve-AppPath $root "logs/errors.log"
    Ensure-Parent $err
    if (-not (Test-Path -LiteralPath $err)) { Set-Content -LiteralPath $err -Value "" -Encoding UTF8 }

    Write-Host "Workspace initialized."
    Write-Host "1) Update source in $cfgPath"
    Write-Host "2) Run: .\job-harvester.ps1 run"
}

function Watch-Loop([string]$configPath, [int]$intervalMinutes) {
    if ($intervalMinutes -lt 1) { throw "IntervalMinutes must be at least 1." }
    Write-Host ("Watch mode started. Interval: {0} minute(s)." -f $intervalMinutes)
    while ($true) {
        $r = Invoke-Harvest $configPath
        Write-Host ("[{0}] fetched={1}, matched={2}, added={3}, updated={4}, errors={5}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $r.fetched, $r.matched, $r.added, $r.updated, $r.errors)
        Start-Sleep -Seconds ($intervalMinutes * 60)
    }
}

try {
    switch ($Command) {
        "init" { Init-Workspace $Config; break }
        "run" {
            $run = Invoke-Harvest $Config
            Write-Host ("Run finished: fetched={0}, matched={1}, added={2}, updated={3}, totalStored={4}, errors={5}" -f $run.fetched, $run.matched, $run.added, $run.updated, $run.totalStored, $run.errors)
            break
        }
        "watch" { Watch-Loop $Config $IntervalMinutes; break }
        "list" { Show-List $Config $SortBy $Descending.IsPresent $TitleContains $CityContains $MinSalary $Top; break }
        "export" { Export-Data $Config $Format $Output $SortBy $Descending.IsPresent $TitleContains $CityContains $MinSalary; break }
    }
}
catch {
    Write-Host ("Error: {0}" -f $_.Exception.Message)
    exit 1
}
