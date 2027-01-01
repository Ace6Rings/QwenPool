# Windows PowerShell 5.1+ | QwenPool Coordinator
param(
    [Parameter(Mandatory=$true)][ValidateSet('User','Check')] [string]$Role
)
$ErrorActionPreference = 'Stop'
$expected = '8f9157bb801fcb42523e8414b2c06080277dc5f5463aa9a0676898f183834081'
$archive = Join-Path $PSScriptRoot 'QwenPool-Coordinator.zip'
function Find-PoolPython {
    foreach ($name in 'py.exe','python.exe') {
        $exe = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (!$exe -or $exe.Source -like '*\WindowsApps\python.exe') { continue }
        $opts = @()
        if ($name -eq 'py.exe') { $opts = @('-3') }
        $path = & $exe.Source @opts -I -c "import sys, tkinter; print(sys.executable if sys.version_info >= (3,10) else '')"
        if ($LASTEXITCODE -eq 0 -and $path) { return $path }
    }
}
function Request-PoolInstall($id,$site) {
    if ($Role -eq 'Check' -or !(Get-Command winget.exe -ErrorAction SilentlyContinue) -or
        (Read-Host "Install $id with Windows Package Manager? [y/N]") -ne 'y') {
        throw "Install $id from $site and reopen this launcher."
    }
    & winget.exe install --exact --id $id --source winget
    if ($LASTEXITCODE -ne 0) { throw "Installation incomplete. Visit $site and reopen this launcher." }
}
try {
    Write-Host "QwenPool Coordinator  /  $Role" -ForegroundColor Cyan
    $python = Find-PoolPython
    if (!$python) {
        Request-PoolInstall 'Python.Python.3.12' 'https://www.python.org/downloads/windows/'
        $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
        $python = Find-PoolPython
        if (!$python) { throw 'Reopen the launcher after installing Python 3.10 or newer.' }
    }
    $ts = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
    foreach ($base in @($env:ProgramW6432, ${env:ProgramFiles(x86)})) {
        if ($base -and !(Test-Path -LiteralPath $ts)) {
            $candidate = Join-Path $base 'Tailscale\tailscale.exe'
            if (Test-Path -LiteralPath $candidate) { $ts = $candidate }
        }
    }
    if (!(Test-Path -LiteralPath $ts)) {
        Request-PoolInstall 'Tailscale.Tailscale' 'https://tailscale.com/download/windows'
        if (!(Test-Path -LiteralPath $ts)) { throw 'Finish Tailscale setup and reopen the launcher.' }
    }
    $env:PYTHONNOUSERSITE = '1'
    $env:PYTHONPATH = ''
    if (!(Test-Path -LiteralPath $archive)) { throw 'Extract the entire package. Keep QwenPool-Coordinator.zip beside this script.' }
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $expected) {
        throw "Package verification failed. Replace $archive with the bundled Coordinator archive"
    }
    Write-Host 'Python and Tailscale found. Release checksum verified.'
    $mode = @{Coordinator='hub';Host='host-ui';User='devices';Check='check'}[$Role]
    if ($Role -ne 'Check') {
        while ($true) {
            $status = & $ts status --json | ConvertFrom-Json
            if ($status.BackendState -eq 'Running' -and $status.Self.Online) {
                Write-Host "Connected as $($status.Self.HostName) on $($status.CurrentTailnet.Name)"
                break
            } else {
                Write-Host 'Use your own Tailscale login. Accept your network invitation first.'
                if ((Read-Host 'Connect Tailscale now? [y/N]') -ne 'y') { exit 0 }
                & $ts up
                if ($LASTEXITCODE -ne 0) { throw 'Connect using the Tailscale tray icon, then retry.' }
            }
        }
        Write-Host 'Verify and approve devices in the desktop window. No keys to exchange.'
    }
    # Use a new caller-only root. Never change ACLs on an existing file or directory.
    $account = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($account)
    if ($principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Close this window and double-click User.cmd normally, without Run as administrator.'
    }
    $private = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'QwenPoolCaller-v1'
    if (!(Test-Path -LiteralPath $private)) {
        $acl = [Security.AccessControl.DirectorySecurity]::new()
        $acl.SetAccessRuleProtection($true,$false)
        $acl.SetOwner($account.User)
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($account.User,'FullControl','ContainerInherit,ObjectInherit','None','Allow'))
        [IO.Directory]::CreateDirectory($private,$acl) | Out-Null
    }
    $dir = Get-Item -LiteralPath $private -Force
    if (!$dir.PSIsContainer -or ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'The caller folder must be an ordinary local directory.'
    }
    $env:LOCALAPPDATA = $private
    # Run only the verified archive. Fresh extraction avoids stale code on repeat runs.
    $bootstrap = @"
import hashlib, pathlib, subprocess, sys, tempfile, zipfile
archive, expected, mode = sys.argv[1:]
with open(archive,'rb') as src:
    if hashlib.sha256(src.read()).hexdigest() != expected:
        sys.exit('Package changed during setup.')
    with tempfile.TemporaryDirectory(prefix='QwenPoolRun-') as tmp:
        with zipfile.ZipFile(src) as package:
            package.extractall(tmp)
        root = pathlib.Path(tmp) / 'QwenPool-0.1.6-rc2'
        sys.path.insert(0,str(root))
        import pool, identity, os
        try:
            private = pathlib.Path(os.environ['LOCALAPPDATA'])
            pool.verify_private(private,'dir')
            store = identity.Store()
            print('Private caller folder verified.',flush=True)
            if mode == 'check':
                import tempfile as tf
                with tf.TemporaryDirectory(dir=private) as tmpcheck:
                    db=identity.Store(pathlib.Path(tmpcheck)/'check')
                    a=dict(id='a',tail='test',ip='100.64.0.1',name='a',user='1')
                    b=dict(id='b',tail='test',ip='100.64.0.2',name='b',user='2')
                    db.remember(a,b,'user')
                    assert db.trusted(a,b,'user')
                    db.revoke(a,b,'user')
                    assert not db.trusted(a,b,'user')
                    print('PASS  Saved and revoked a temporary test approval.')
                sys.exit(0)
        except (OSError,pool.PoolError) as exc:
            sys.exit('Private caller folder check failed: '+str(exc))
        try:
            result = subprocess.run([sys.executable,'-B','-X','utf8','pilot.py',mode],cwd=root)
        except KeyboardInterrupt:
            sys.exit(0)
        sys.exit(result.returncode)
"@
    & $python -I -B -c $bootstrap $archive $expected $mode
    if ($LASTEXITCODE -ne 0) { throw 'Session stopped. Check the message above and retry.' }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Yellow
    exit 1
}
