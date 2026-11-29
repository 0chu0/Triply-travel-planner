<#
.SYNOPSIS
    Triply 一键部署脚本：把本地改动同步到云服务器并重建后端容器。

.DESCRIPTION
    自动处理三类文件，避免手动 scp + build 出错：
      1) frontend/**     → 挂载卷，scp 覆盖后 force-recreate 即生效（无需重建镜像）
      2) app/** 及 scripts/** → 后端代码打进镜像，必须 docker compose up -d --build
      3) .env           → 环境变量，改后必须 force-recreate（restart 不重读 env_file）

    用法（在项目根目录下）：
      .\deploy.ps1                # 增量同步：只上传本次有改动的文件，改后端则自动 --build
      .\deploy.ps1 -Build         # 强制全量重建（等价于改了后端代码）
      .\deploy.ps1 -FrontendOnly  # 只同步 frontend 并 force-recreate（最快）
      .\deploy.ps1 -All           # 全量上传 app/scripts/frontend/.env 并重建
      .\deploy.ps1 -SkipBuild     # 只 scp，不重建（罕见：确认容器会自动热加载时才用）

.NOTES
    私钥/服务器地址/远端路径集中配置在下方 CONFIG 区，改动时只需改这里。
#>
param(
    [switch]$Build,         # 强制重建镜像
    [switch]$FrontendOnly,  # 只同步前端
    [switch]$All,           # 全量上传
    [switch]$SkipBuild      # 只上传不重建
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"  # 去掉 scp 进度条刷屏

# ================= CONFIG（通过环境变量配置） =================
$SSH_KEY   = if ($env:TRIPLY_SSH_KEY) { $env:TRIPLY_SSH_KEY } else { Join-Path $HOME ".ssh\travel-planner.pem" }
$REMOTE    = $env:TRIPLY_REMOTE
$REMOTE_DIR = if ($env:TRIPLY_REMOTE_DIR) { $env:TRIPLY_REMOTE_DIR } else { "/root/travel-planner" }
$PUBLIC_URL = if ($env:TRIPLY_PUBLIC_URL) { $env:TRIPLY_PUBLIC_URL } else { "http://<server>:8000/app/" }
$CONTAINER = "travel_backend"
$LOCAL_ROOT = Split-Path -Parent $MyInvocation.MyCommand.Path
# ======================================================

function Log { param([string]$Msg, [string]$Color = "White") Write-Host $Msg -ForegroundColor $Color }
function LogOk  { param([string]$Msg) Log "[OK]   $Msg" Green }
function LogWarn{ param([string]$Msg) Log "[WARN] $Msg" Yellow }
function LogErr { param([string]$Msg) Log "[ERR]  $Msg" Red }

# SSH 选项：禁用主机密钥提示，避免首次连接卡住
$SSH_OPTS = @("-i", $SSH_KEY, "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=25")

# ---------- 0. 前置检查 ----------
Log "==============================================" Cyan
Log " Triply 一键部署" Cyan
Log "==============================================" Cyan

if ([string]::IsNullOrWhiteSpace($REMOTE)) { LogErr "请先设置 TRIPLY_REMOTE，例如 root@server"; exit 1 }
if (-not (Test-Path $SSH_KEY)) { LogErr "私钥不存在: $SSH_KEY。可设置 TRIPLY_SSH_KEY 指定路径"; exit 1 }
if (-not (Test-Path (Join-Path $LOCAL_ROOT "docker-compose.yml"))) {
    LogErr "未在项目根目录运行（找不到 docker-compose.yml）: $LOCAL_ROOT"; exit 1
}

function Test-SSH {
    & ssh @SSH_OPTS $REMOTE "echo SSH_OK" 2>$null
    return ($LASTEXITCODE -eq 0)
}
Log "检查 SSH 连通性..."
if (-not (Test-SSH)) {
    LogErr "SSH 连接失败，请确认私钥/网络/服务器状态"; exit 1
}
LogOk "SSH 连通"

# ---------- 1. 决定要上传哪些文件 ----------
function Get-TrackedFiles {
    # 参与部署的顶层：app、scripts、frontend、.env
    $items = @()
    foreach ($dir in @("app", "scripts", "frontend")) {
        if (Test-Path (Join-Path $LOCAL_ROOT $dir)) {
            Get-ChildItem -Path (Join-Path $LOCAL_ROOT $dir) -Recurse -File -ErrorAction SilentlyContinue |
                Where-Object { $_.FullName -notmatch "__pycache__|\.pyc$|\.log$" } |
                ForEach-Object { $items += $_.FullName }
        }
    }
    $envPath = Join-Path $LOCAL_ROOT ".env"
    if (Test-Path $envPath) { $items += $envPath }
    return $items
}

# 用 git 判断"本次改了哪些文件"（更可靠）；无 git 仓库时退回全量
# 覆盖四类来源：已暂存 + 未暂存 + 未跟踪 + 已提交但尚未 push 的提交
# （最后一类很关键：工作树干净时前两类全为空，只有它能识别出改动）
function Get-ChangedFiles {
    $gitChanged = @()
    try {
        $staged = @(git -C $LOCAL_ROOT diff --cached --name-only 2>$null)
        $unstaged = @(git -C $LOCAL_ROOT diff --name-only 2>$null)
        $untracked = @(git -C $LOCAL_ROOT ls-files --others --exclude-standard 2>$null)
        $unpushed = @(git -C $LOCAL_ROOT diff --name-only "@{u}..HEAD" 2>$null)
        if ($unpushed.Count -eq 0) {
            # 尚未设置上游分支时退回和 origin/master 比
            $unpushed = @(git -C $LOCAL_ROOT diff --name-only "origin/master..HEAD" 2>$null)
        }
        $gitChanged = @($staged + $unstaged + $untracked + $unpushed |
            Where-Object { $_ } | Sort-Object -Unique)
        # 只保留参与部署的文件（app/scripts/frontend）
        $gitChanged = @($gitChanged | Where-Object { $_ -match "^(app|scripts|frontend)/" })
    } catch { $gitChanged = @() }

    return @($gitChanged | ForEach-Object { Join-Path $LOCAL_ROOT ($_ -replace "/", "\") })
}

# .env 被 .gitignore 忽略，git 永远感知不到它 → 用内容哈希与"上次已上传"的哈希比较
function Test-EnvChanged {
    $envPath = Join-Path $LOCAL_ROOT ".env"
    if (-not (Test-Path $envPath)) { return $false }
    $marker = Join-Path $LOCAL_ROOT ".workbuddy\.deploy_env_hash"
    $last = ""
    if (Test-Path $marker) {
        $last = (Get-Content $marker -Raw -ErrorAction SilentlyContinue)
        if ($null -eq $last) { $last = "" }
        $last = $last.Trim()
    }
    $now = (Get-FileHash -Path $envPath -Algorithm SHA256).Hash
    return ($now -ne $last)
}

# 上传成功后记录 .env 的内容哈希，作为下次比较基准
function Save-EnvHash {
    $envPath = Join-Path $LOCAL_ROOT ".env"
    if (-not (Test-Path $envPath)) { return }
    $dir = Join-Path $LOCAL_ROOT ".workbuddy"
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    (Get-FileHash -Path $envPath -Algorithm SHA256).Hash |
        Set-Content -Encoding ASCII (Join-Path $dir ".deploy_env_hash")
}

$files = @()
if ($All) {
    $files = @(Get-TrackedFiles)
    Log "模式: 全量上传（app/scripts/frontend/.env 全部文件，共 $($files.Count) 个）" Yellow
} elseif ($FrontendOnly) {
    $files = @(Get-ChildItem -Path (Join-Path $LOCAL_ROOT "frontend") -Recurse -File |
        Where-Object { $_.FullName -notmatch "__pycache__|\.pyc$" })
    Log "模式: 仅前端（共 $($files.Count) 个）" Yellow
} else {
    # 注意：Get-ChangedFiles 返回空数组时用 @() 收，避免 @($null) 变成"含 1 个 null 元素"
    $files = @(Get-ChangedFiles | Where-Object { $_ })
    # .env 被 gitignore，git 感知不到；单独用内容哈希判断是否变化
    $envChanged = Test-EnvChanged
    if ($envChanged) { $files += (Join-Path $LOCAL_ROOT ".env") }
    if ($files.Count -eq 0) {
        LogWarn "未检测到改动文件（工作树干净且与上游一致），或不是 git 仓库。改用全量上传。"
        $files = @(Get-TrackedFiles)
        Log "模式: 全量上传（共 $($files.Count) 个文件）" Yellow
    } else {
        Log "模式: 增量同步（本次改动 $($files.Count) 个文件）" Yellow
    }
}

if ($files.Count -eq 0) {
    LogWarn "没有需要上传的文件，退出。"
    exit 0
}

# ---------- 2. 批量 scp（按顶层目录打包，避免逐文件 63 个连接瞬间打满 sshd 的 MaxStartups 被限流） ----------
function Invoke-Scp {
    param([string[]]$Sources, [string]$RemoteTarget, [switch]$Recursive)
    $scpArgs = @("-i", $SSH_KEY, "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=25")
    if ($Recursive) { $scpArgs += "-r" }
    $scpArgs += $Sources
    $scpArgs += "$REMOTE`:$RemoteTarget"

    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"   # scp 的 stderr 不应升级为终止错误
    $ok = $false
    try {
        for ($a = 1; $a -le 3; $a++) {
            & scp @scpArgs 2>$null
            if ($LASTEXITCODE -eq 0) { $ok = $true; break }
            if ($a -lt 3) { Start-Sleep -Seconds 2; LogWarn "  连接超时，2 秒后重试 ($a/3)..." }
        }
    } finally {
        $ErrorActionPreference = $prevEAP
    }
    return $ok
}

# 分类：本次改动涉及哪些顶层桶（每个桶一次 scp 连接，远少于逐文件）
$hasBackend = $false
$hasFrontend = $false
$hasEnv = $false
$buckets = @{ app = $false; scripts = $false; frontend = $false; env = $false }
foreach ($f in $files) {
    $rel = $f.Substring($LOCAL_ROOT.Length + 1)
    if ($rel -match "^(app|scripts|frontend)/") { $buckets[$Matches[1]] = $true }
    elseif ($rel -eq ".env") { $buckets["env"] = $true }
}
if ($buckets["app"] -or $buckets["scripts"]) { $hasBackend = $true }
if ($buckets["frontend"]) { $hasFrontend = $true }
if ($buckets["env"]) { $hasEnv = $true }

$okBuckets = 0; $failBuckets = 0
if ($buckets["app"]) {
    if (Invoke-Scp -Sources (Join-Path $LOCAL_ROOT "app") -RemoteTarget $REMOTE_DIR -Recursive) { $okBuckets++; Log "  上传目录 app/" DarkGray }
    else { $failBuckets++; LogErr "  上传失败 app/" }
}
if ($buckets["scripts"]) {
    if (Invoke-Scp -Sources (Join-Path $LOCAL_ROOT "scripts") -RemoteTarget $REMOTE_DIR -Recursive) { $okBuckets++; Log "  上传目录 scripts/" DarkGray }
    else { $failBuckets++; LogErr "  上传失败 scripts/" }
}
if ($buckets["frontend"]) {
    if (Invoke-Scp -Sources (Join-Path $LOCAL_ROOT "frontend") -RemoteTarget $REMOTE_DIR -Recursive) { $okBuckets++; Log "  上传目录 frontend/" DarkGray }
    else { $failBuckets++; LogErr "  上传失败 frontend/" }
}
if ($buckets["env"]) {
    if (Invoke-Scp -Sources (Join-Path $LOCAL_ROOT ".env") -RemoteTarget "$REMOTE_DIR/.env") { $okBuckets++; Log "  上传 .env" DarkGray }
    else { $failBuckets++; LogErr "  上传失败 .env" }
}
LogOk "上传完成：成功 $okBuckets 个目录/文件，失败 $failBuckets 个"

if ($failBuckets -gt 0) {
    LogErr "有上传失败，中止部署（避免半成品上线）。可重新运行本脚本重试。"
    exit 1
}

# 上传成功后才记录 .env 哈希，供下次增量比较
if ($hasEnv) { Save-EnvHash }

# ---------- 3. 重建 / 重启容器 ----------
$needBuild = $Build -or $hasBackend   # 后端代码改动 → 必须 --build
$needRecreate = $needBuild -or $hasEnv -or $hasFrontend -or $All

if ($SkipBuild) {
    LogWarn "-SkipBuild：只上传，不重启容器。"
} elseif ($needBuild) {
    Log "检测到后端代码改动 → 重建镜像并重启（docker compose up -d --build backend）" Yellow
    $remoteCmd = "cd $REMOTE_DIR && docker compose up -d --build backend"
    & ssh @SSH_OPTS $REMOTE $remoteCmd 2>&1 | ForEach-Object { Log $_ DarkGray }
    if ($LASTEXITCODE -ne 0) { LogErr "重建失败，请检查上方构建日志"; exit 1 }
    LogOk "重建完成"
} elseif ($needRecreate) {
    Log "仅前端/环境变量改动 → force-recreate（不重建镜像）" Yellow
    $remoteCmd = "cd $REMOTE_DIR && docker compose up -d --force-recreate backend"
    & ssh @SSH_OPTS $REMOTE $remoteCmd 2>&1 | ForEach-Object { Log $_ DarkGray }
    if ($LASTEXITCODE -ne 0) { LogErr "force-recreate 失败"; exit 1 }
    LogOk "容器已重建"
}

# ---------- 4. 等待健康 ----------
if (-not $SkipBuild) {
    Log "等待容器健康（最多 120 秒）..." Yellow
    $healthy = $false
    for ($i = 0; $i -lt 24; $i++) {
        Start-Sleep -Seconds 5
        $status = & ssh @SSH_OPTS $REMOTE "docker ps --filter name=$CONTAINER --format '{{.Status}}'" 2>$null
        $status = ($status -join " ")
        if ($status -match "healthy") { $healthy = $true; break }
        if ($status -match "Exited|Restarting") {
            LogErr "容器异常: $status"
            & ssh @SSH_OPTS $REMOTE "docker logs $CONTAINER --tail 30" 2>&1 | ForEach-Object { Log $_ DarkGray }
            exit 1
        }
    }
    if ($healthy) { LogOk "容器已 healthy" }
    else { LogWarn "容器尚未在 120 秒内进入 healthy（可能仍在加载 MCP 工具），请稍后自行确认。" }
}

# ---------- 5. 汇总 ----------
Log "==============================================" Cyan
LogOk "部署流程结束。"
if (-not $SkipBuild) {
    Log "访问地址: $PUBLIC_URL" Green
}
Log "==============================================" Cyan
