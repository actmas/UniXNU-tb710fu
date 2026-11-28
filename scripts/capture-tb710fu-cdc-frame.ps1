function Invoke-Tb710fuCdcFrameCapture {
    <#
    .SYNOPSIS
    Capture one paired TB710FU frame from an already-open CDC SerialPort.
    .DESCRIPTION
    Dot-source this file and pass the open SerialPort from the watcher. The
    watcher gives this function exclusive use of the port until it returns.
    OnData receives each raw serial chunk for the watcher's normal logging.
    The separate transcript contains accepted protocol replies for the PNG
    decoder. The function restores WriteTimeout and leaves the port open.
    #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)] [object] $Port,
        [Parameter(Mandatory)] [string] $TranscriptPath,
        [scriptblock] $OnData,
        [ValidateRange(1, 120000)] [int] $ReadyTimeoutMs = 15000,
        [ValidateRange(1, 10000)] [int] $RowTimeoutMs = 350,
        [ValidateRange(1, 300000)] [int] $CaptureTimeoutMs = 45000,
        [ValidateRange(1, 10)] [int] $RowAttempts = 3,
        [ValidateRange(1, 1000)] [int] $PollIntervalMs = 150
    )

    if (-not $Port.IsOpen) { throw 'The CDC serial port must already be open.' }
    $resolvedPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($TranscriptPath)
    $null = [System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($resolvedPath))
    $originalWriteTimeout = $Port.WriteTimeout
    $timer = [System.Diagnostics.Stopwatch]::StartNew()
    $receive = @{ Tail = '' }
    $prefix = 'TB710FU FRAME '
    $statusPattern = [regex] 'TB710FU FRAME status state=(?<state>disabled|idle|armed|capturing|ready) id=(?<id>[0-9]{1,10}) w=120 h=75(?:\s|$)'
    $readyPattern = [regex] '\bus=[0-9]+ format=[0-9a-f]{8} source_w=[0-9]+ source_h=[0-9]+(?:\s|$)'
    $errorPattern = [regex] 'TB710FU FRAME error reason=(?<reason>[a-z-]+)(?:\s|$)'

    function Receive-FrameReply([string] $Command, [regex] $Pattern, [long] $Deadline) {
        $remaining = $Deadline - $timer.ElapsedMilliseconds
        if ($remaining -le 0) { return }
        if (-not $Port.IsOpen) { throw 'The CDC serial port closed during capture.' }
        $writeBudget = if ($originalWriteTimeout -gt 0) { $originalWriteTimeout } else { 250 }
        $Port.WriteTimeout = [int][Math]::Min($remaining, [Math]::Min(250, $writeBudget))
        $Port.Write("$Command`n")

        do {
            $chunk = $Port.ReadExisting()
            if ($chunk.Length -gt 0) {
                if ($OnData) { & $OnData $chunk | Out-Null }
                $text = $receive.Tail + $chunk
                $lineEnd = $text.LastIndexOf("`n")
                # A complete frame record is under 560 characters.
                $receive.Tail = $text.Substring([Math]::Max($lineEnd + 1, $text.Length - 1024))
                if ($lineEnd -ge 0) {
                    $reply = $null
                    foreach ($line in $text.Substring(0, $lineEnd).Split("`n")) {
                        $match = $Pattern.Match($line)
                        if ($match.Success) {
                            $record = $line.Substring($match.Index).TrimEnd()
                            if ($match.Groups['state'].Value -eq 'ready' -and -not $readyPattern.IsMatch($record)) {
                                continue
                            }
                            if ($match.Groups['id'].Value -and [long]$match.Groups['id'].Value -gt [uint32]::MaxValue) {
                                continue
                            }
                            $reply = @{ Record = $record; Match = $match; Error = $null }
                            continue
                        }
                        $errorMatch = $errorPattern.Match($line)
                        if ($errorMatch.Success -and ($null -eq $reply -or $reply.Error)) {
                            $reply = @{ Record = $line.Substring($errorMatch.Index).TrimEnd()
                                        Match = $null; Error = $errorMatch.Groups['reason'].Value }
                        }
                    }
                    if ($null -ne $reply) { return $reply }
                }
            }
            $remaining = $Deadline - $timer.ElapsedMilliseconds
            if ($remaining -gt 0) { Start-Sleep -Milliseconds ([int][Math]::Min(10, $remaining)) }
        } while ($timer.ElapsedMilliseconds -lt $Deadline)
    }

    $transcript = [System.IO.StreamWriter]::new($resolvedPath, $false, [System.Text.UTF8Encoding]::new($false))
    try {
        $transcript.AutoFlush = $true
        $readyDeadline = [Math]::Min($ReadyTimeoutMs, $CaptureTimeoutMs)
        $status = $null
        for ($attempt = 0; $attempt -lt $RowAttempts -and $timer.ElapsedMilliseconds -lt $readyDeadline; $attempt++) {
            $deadline = [Math]::Min($readyDeadline, $timer.ElapsedMilliseconds + $RowTimeoutMs)
            $status = Receive-FrameReply 'frame status' $statusPattern $deadline
            if ($status -and $status.Error -ne 'busy') { break }
        }
        if (-not $status -or $status.Error -eq 'busy') { throw 'Timed out querying the CDC frame status.' }
        if ($status.Error) { throw "CDC frame status failed: $($status.Error)." }
        $initialState = $status.Match.Groups['state'].Value
        $initialId = [uint32]$status.Match.Groups['id'].Value
        if ($initialState -eq 'disabled') { throw 'CDC frame capture is disabled. Enable tb710fu-gop-frame=1.' }

        $initialInProgress = $initialState -in ('armed', 'capturing')
        $command = if ($initialInProgress) { 'frame status' } else { 'frame arm' }
        $frameId = 0
        while ($timer.ElapsedMilliseconds -lt $readyDeadline) {
            $deadline = [Math]::Min($readyDeadline, $timer.ElapsedMilliseconds + $RowTimeoutMs)
            $status = Receive-FrameReply $command $statusPattern $deadline
            if ($status -and $status.Error -and $status.Error -ne 'busy') {
                throw "CDC frame $command failed: $($status.Error)."
            }
            # A timed-out arm can still have reached the board. Poll status
            # after it so a late arm cannot invalidate a just-captured frame.
            if (-not $status -or -not $status.Error) { $command = 'frame status' }
            if ($status -and -not $status.Error) {
                $state = $status.Match.Groups['state'].Value
                $id = [uint32]$status.Match.Groups['id'].Value
                if ($state -eq 'disabled') { throw 'CDC frame capture became disabled.' }
                if ($state -eq 'ready' -and $id -ne 0 -and ($id -ne $initialId -or $initialInProgress)) {
                    $frameId = $id
                    $transcript.WriteLine($status.Record)
                    break
                }
                if ($state -eq 'idle') { $command = 'frame arm' }
            }
            $remaining = $readyDeadline - $timer.ElapsedMilliseconds
            if ($remaining -gt 0) { Start-Sleep -Milliseconds ([int][Math]::Min($PollIntervalMs, $remaining)) }
        }
        if ($frameId -eq 0) { throw 'Timed out waiting for a new ready CDC frame.' }

        $rows = 0
        foreach ($side in 'src', 'dst') {
            for ($row = 0; $row -lt 75; $row++) {
                $command = "frame read $frameId $side $row"
                $rowPattern = [regex] "${prefix}row id=$frameId side=$side y=$row data=[0-9a-f]{480}(?:\s|$)"
                $received = $false
                for ($attempt = 0; $attempt -lt $RowAttempts -and $timer.ElapsedMilliseconds -lt $CaptureTimeoutMs; $attempt++) {
                    $deadline = [Math]::Min($CaptureTimeoutMs, $timer.ElapsedMilliseconds + $RowTimeoutMs)
                    $reply = Receive-FrameReply $command $rowPattern $deadline
                    if ($reply -and -not $reply.Error) {
                        $transcript.WriteLine($reply.Record)
                        $received = $true
                        $rows++
                        break
                    }
                    if ($reply -and $reply.Error -ne 'busy') {
                        throw "CDC frame $frameId $side row $row failed: $($reply.Error)."
                    }
                }
                if (-not $received) { throw "Timed out reading CDC frame $frameId $side row $row ($rows/150 rows retained)." }
                $remaining = $CaptureTimeoutMs - $timer.ElapsedMilliseconds
                if ($rows -lt 150 -and $remaining -gt 0) { Start-Sleep -Milliseconds ([int][Math]::Min(10, $remaining)) }
            }
        }
        [pscustomobject]@{ FrameId = $frameId; Rows = $rows; TranscriptPath = $resolvedPath }
    } finally {
        try { $Port.WriteTimeout = $originalWriteTimeout }
        finally { $transcript.Dispose() }
    }
}
