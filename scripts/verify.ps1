param(
  [int]$Port = 7897,
  [switch]$Quiet
)
# Verify the local mihomo mixed port end-to-end (no system proxy change needed).
$proxy = "http://127.0.0.1:$Port"
$checks = @(
  @{ name = 'baidu (CN direct)'; url = 'https://www.baidu.com/' },
  @{ name = 'github (AUTO)';     url = 'https://github.com/' },
  @{ name = 'chatgpt robots';    url = 'https://chatgpt.com/robots.txt' },
  @{ name = 'x.com';             url = 'https://x.com/robots.txt' }
)
$failed = 0
foreach ($c in $checks) {
  $raw = & curl.exe -sS -m 20 -o NUL -x $proxy -w "%{http_code} %{time_total}" $c.url 2>$null
  $code = 0; $time = ''
  if ($raw -match '^(\d+)\s+([\d.]+)') { $code = [int]$Matches[1]; $time = $Matches[2] }
  $ok = ($code -ge 200 -and $code -lt 400)
  if (-not $ok) { $failed++ }
  if (-not $Quiet) {
    $status = if ($ok) { 'OK  ' } else { 'FAIL' }
    Write-Output ("{0} {1,-20} HTTP {2}  {3}s" -f $status, $c.name, $code, $time)
  }
}
if ($failed -gt 0) {
  Write-Output "FAILED $failed / $($checks.Count) via $proxy"
  exit 1
}
if (-not $Quiet) { Write-Output "ALL OK via $proxy" }
exit 0
