function Invoke-Tb710fuReturnToEdl {
    <#
    .SYNOPSIS
    Request EDL on the TB710FU CDC interface and wait for Windows to enumerate the QDLoader.
    .DESCRIPTION
    Dot-source this file. Pass the watcher's open serial port in -Port, or let the function
    open the matching CDC port. A supplied port stays owned by the caller. Success returns
    the verified EDL device and attempt count. A timeout throws with the last observation.
    #>
    [CmdletBinding()]
    param(
        [object] $Port,
        [ValidatePattern('^COM[1-9][0-9]*$')] [string] $CdcPortName = 'COM5',
        [ValidatePattern('^COM[1-9][0-9]*$')] [string] $EdlPortName = 'COM3',
        [Alias('LogPath')] [string] $TranscriptPath,
        [ValidateRange(1, 600)] [int] $TimeoutSeconds = 60
    )

    if ($Port -and $Port.PortName -ne $CdcPortName) {
        throw "The supplied port is $($Port.PortName), expected $CdcPortName."
    }
    $cdcName = '\(' + [regex]::Escape($CdcPortName) + '\)\s*$'
    $edlName = '\(' + [regex]::Escape($EdlPortName) + '\)\s*$'
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $attempts = 0
    $nextAttempt = 0
    $worker = $null
    $writer = $null
    $lastObservation = 'waiting for the tablet to enumerate'
    $lastFailure = ''
    if ($TranscriptPath) {
        $path = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($TranscriptPath)
        $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($path))
        $writer = [IO.StreamWriter]::new($path, $true, [Text.UTF8Encoding]::new($false))
        $writer.AutoFlush = $true
    }
    function Write-EdlRecord([string] $Value) {
        $entry = '+{0:N1}s {1}' -f $clock.Elapsed.TotalSeconds, $Value
        Write-Verbose $entry
        if ($writer) { $writer.WriteLine($entry) }
    }

    # On Windows a stale USB serial driver can block SerialPort.Open() even with a read or
    # write timeout. Isolate that open so the caller can still check PnP and its deadline.
    $sendFromNewPort = {
        param([string] $Name)
        $serial = [IO.Ports.SerialPort]::new($Name, 115200, 'None', 8, 'One')
        try {
            $serial.DtrEnable = $true
            $serial.RtsEnable = $true
            $serial.WriteTimeout = 1500
            $serial.Open()
            Start-Sleep -Milliseconds 350
            $serial.Write("edl`r`n")
            'CDC command written'
        } catch {
            $_.Exception.Message
        } finally {
            $serial.Dispose()
        }
    }

    try {
        do {
            try {
                $devices = @(Get-PnpDevice -PresentOnly -Class Ports -ErrorAction Stop)
            } catch {
                $devices = @()
                $lastFailure = $_.Exception.Message
            }
            $cdc = $devices | Where-Object {
                $_.Status -eq 'OK' -and $_.FriendlyName -match $cdcName -and
                    $_.InstanceId -eq 'USB\VID_1209&PID_0001\TB710FUCDC001'
            } | Select-Object -First 1
            $edl = $devices | Where-Object {
                $_.Status -eq 'OK' -and $_.FriendlyName -match $edlName -and
                    $_.InstanceId -match '^USB\\VID_05C6&PID_9008(?:&[^\\]+)?\\'
            } | Select-Object -First 1
            if ($edl -and -not $cdc) {
                Write-EdlRecord "Confirmed Qualcomm 9008 on $EdlPortName ($($edl.InstanceId))"
                return [pscustomobject]@{
                    Confirmed = $true
                    EdlPort = $EdlPortName
                    InstanceId = $edl.InstanceId
                    Attempts = $attempts
                    ElapsedSeconds = $clock.Elapsed.TotalSeconds
                }
            }
            if ($worker -and $worker.State -in 'Completed','Failed','Stopped') {
                $message = (Receive-Job -Job $worker -ErrorAction SilentlyContinue) -join ' '
                if ($message) {
                    Write-EdlRecord $message
                    if ($message -ne 'CDC command written') { $lastFailure = $message }
                }
                Remove-Job -Job $worker -Force
                $worker = $null
            }
            if ($edl -and $cdc) {
                $lastObservation = "Both CDC on $CdcPortName and Qualcomm 9008 on $EdlPortName are present; waiting for the CDC instance to disappear"
            } elseif ($cdc) {
                $lastObservation = "TB710FU CDC remains on $CdcPortName"
            } else {
                $lastObservation = "Waiting for $EdlPortName or $CdcPortName"
            }
            if ($cdc -and -not $edl -and -not $worker -and $clock.ElapsedMilliseconds -ge $nextAttempt) {
                $attempts++
                Write-EdlRecord "Requesting edl on $CdcPortName (attempt $attempts)"
                if ($Port -and $Port.IsOpen) {
                    $savedTimeout = $Port.WriteTimeout
                    try {
                        $Port.WriteTimeout = 1500
                        $Port.Write("edl`r`n")
                    } catch {
                        $lastFailure = $_.Exception.Message
                        Write-EdlRecord $lastFailure
                    } finally {
                        try { $Port.WriteTimeout = $savedTimeout } catch { Write-EdlRecord $_.Exception.Message }
                    }
                } else {
                    $worker = Start-Job -ScriptBlock $sendFromNewPort -ArgumentList $CdcPortName -ErrorAction Stop
                }
                $nextAttempt = $clock.ElapsedMilliseconds + 4000
            }
            $remaining = 1000 * $TimeoutSeconds - $clock.ElapsedMilliseconds
            if ($remaining -gt 0) { Start-Sleep -Milliseconds ([int][Math]::Min(350, $remaining)) }
        } while ($clock.Elapsed.TotalSeconds -lt $TimeoutSeconds)
        $message = "Qualcomm 9008 on $EdlPortName was not confirmed within $TimeoutSeconds seconds. $lastObservation."
        if ($lastFailure) { $message += " $lastFailure" }
        Write-EdlRecord $message
        throw $message
    } finally {
        if ($worker) { Remove-Job -Job $worker -Force -ErrorAction SilentlyContinue }
        if ($writer) { $writer.Dispose() }
    }
}
