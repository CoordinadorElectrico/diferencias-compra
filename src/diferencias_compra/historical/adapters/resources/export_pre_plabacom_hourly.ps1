param(
    [Parameter(Mandatory = $true)]
    [string] $InputPath,

    [Parameter(Mandatory = $true)]
    [string] $TableName,

    [Parameter(Mandatory = $true)]
    [ValidateSet('balance', 'cmg')]
    [string] $Role,

    [Parameter(Mandatory = $true)]
    [string] $OutputTsv,

    [Parameter(Mandatory = $true)]
    [string] $MetadataJson
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Quote-Identifier {
    param([Parameter(Mandatory = $true)][string] $Name)
    return '[' + $Name.Replace(']', ']]') + ']'
}

function Open-AccessConnection {
    param([Parameter(Mandatory = $true)][string] $Path)

    $providers = @('Microsoft.ACE.OLEDB.16.0', 'Microsoft.ACE.OLEDB.12.0')
    $errors = @()

    foreach ($provider in $providers) {
        $connection = New-Object System.Data.OleDb.OleDbConnection
        $connection.ConnectionString = (
            'Provider={0};Data Source={1};Persist Security Info=False;Mode=Read;' -f
            $provider,
            $Path
        )
        try {
            $connection.Open()
            return [pscustomobject]@{
                Provider = $provider
                Connection = $connection
            }
        }
        catch {
            $errors += ('{0}: {1}' -f $provider, $_.Exception.Message)
            $connection.Dispose()
        }
    }

    throw ('No fue posible abrir {0}. {1}' -f $Path, ($errors -join ' | '))
}

function Convert-DbValueToInvariantText {
    param($Value)

    if ($null -eq $Value -or $Value -is [System.DBNull]) {
        return ''
    }
    if ($Value -is [datetime]) {
        return $Value.ToString(
            'yyyy-MM-ddTHH:mm:ss.fffffff',
            [System.Globalization.CultureInfo]::InvariantCulture
        )
    }
    if ($Value -is [System.IFormattable]) {
        return $Value.ToString(
            $null,
            [System.Globalization.CultureInfo]::InvariantCulture
        )
    }
    return [string]$Value
}

function Convert-ToTsvField {
    param($Value)

    $text = Convert-DbValueToInvariantText -Value $Value
    return '"' + $text.Replace('"', '""') + '"'
}

$input = [System.IO.Path]::GetFullPath($InputPath)
$output = [System.IO.Path]::GetFullPath($OutputTsv)
$metadata = [System.IO.Path]::GetFullPath($MetadataJson)

if (-not (Test-Path -LiteralPath $input -PathType Leaf)) {
    throw "No existe Access de entrada: $input"
}

$outputDir = Split-Path -Parent $output
$metadataDir = Split-Path -Parent $metadata
if ($outputDir) {
    New-Item -ItemType Directory -Path $outputDir -Force | Out-Null
}
if ($metadataDir) {
    New-Item -ItemType Directory -Path $metadataDir -Force | Out-Null
}

$balanceColumns = @(
    'nro_med',
    'nombre_barra',
    'pnudo',
    'clave',
    'nro_lt',
    'clave_LT',
    'Hora_Mensual',
    'propietario',
    'descripcion',
    'MedidaHoraria2',
    'MedidaHoraria',
    'tipo1',
    'CMG_PESO_KWH',
    'VALORIZADO_PESOS',
    'Zona'
)
$cmgColumns = @(
    'ID_Fechakey',
    'CalendarioDia',
    'Hora',
    'Hora_Mensual',
    'nombre_barra',
    'CMG_PESO_KWH'
)

$requestedColumns = if ($Role -eq 'balance') { $balanceColumns } else { $cmgColumns }
$opened = $null
$command = $null
$reader = $null
$writer = $null
$rowCount = [int64]0
$providerUsed = $null

try {
    $opened = Open-AccessConnection -Path $input
    $providerUsed = [string]$opened.Provider
    $table = Quote-Identifier -Name $TableName

    $schemaCommand = $opened.Connection.CreateCommand()
    $schemaCommand.CommandText = "SELECT * FROM $table WHERE 1 = 0"
    $schemaCommand.CommandTimeout = 0
    $schemaReader = $null
    try {
        $schemaReader = $schemaCommand.ExecuteReader()
        $schemaTable = $schemaReader.GetSchemaTable()
        if ($null -eq $schemaTable) {
            throw "No fue posible obtener el schema de $TableName."
        }
        $actualColumns = @(
            $schemaTable.Rows |
                Sort-Object { [int]$_.ColumnOrdinal } |
                ForEach-Object { [string]$_.ColumnName }
        )
    }
    finally {
        if ($null -ne $schemaReader) {
            $schemaReader.Close()
            $schemaReader.Dispose()
        }
        $schemaCommand.Dispose()
    }

    $resolvedColumns = @()
    foreach ($requested in $requestedColumns) {
        $matches = @(
            $actualColumns |
                Where-Object {
                    [string]::Equals(
                        $_,
                        $requested,
                        [System.StringComparison]::OrdinalIgnoreCase
                    )
                }
        )
        if ($matches.Count -ne 1) {
            throw (
                "La tabla {0} no resuelve unívocamente la columna {1}. Matches={2}" -f
                $TableName,
                $requested,
                ($matches -join ', ')
            )
        }
        $resolvedColumns += [pscustomobject]@{
            canonical = $requested
            physical = [string]$matches[0]
        }
    }

    $selectExpressions = @(
        $resolvedColumns |
            ForEach-Object {
                '{0} AS {1}' -f
                (Quote-Identifier -Name $_.physical),
                (Quote-Identifier -Name $_.canonical)
            }
    )

    if ($Role -eq 'balance') {
        $selectExpressions += @"
IIF(
    [MedidaHoraria] IS NULL OR [CMG_PESO_KWH] IS NULL,
    NULL,
    ROUND(CDbl([MedidaHoraria]) * CDbl([CMG_PESO_KWH]), 0)
) AS [__VALORIZADO_RECALC_ACCESS]
"@
    }

    $whereClause = if ($Role -eq 'balance') {
        " WHERE UCASE(TRIM(CSTR([tipo1]))) = 'R'"
    }
    else {
        ''
    }
    $sql = 'SELECT {0} FROM {1}{2}' -f (
        ($selectExpressions -join ', '),
        $table,
        $whereClause
    )
    $command = $opened.Connection.CreateCommand()
    $command.CommandText = $sql
    $command.CommandTimeout = 0
    $reader = $command.ExecuteReader()

    $encoding = New-Object System.Text.UTF8Encoding($false)
    $writer = New-Object System.IO.StreamWriter($output, $false, $encoding)

    $headers = @('__source_row_number')
    for ($index = 0; $index -lt $reader.FieldCount; $index++) {
        $headers += $reader.GetName($index)
    }
    $writer.WriteLine((@($headers | ForEach-Object { Convert-ToTsvField -Value $_ }) -join "`t"))

    while ($reader.Read()) {
        $rowCount += 1
        $fields = @(Convert-ToTsvField -Value $rowCount)
        for ($index = 0; $index -lt $reader.FieldCount; $index++) {
            $value = if ($reader.IsDBNull($index)) { $null } else { $reader.GetValue($index) }
            $fields += Convert-ToTsvField -Value $value
        }
        $writer.WriteLine(($fields -join "`t"))
    }
}
finally {
    if ($null -ne $writer) {
        $writer.Flush()
        $writer.Dispose()
    }
    if ($null -ne $reader) {
        $reader.Close()
        $reader.Dispose()
    }
    if ($null -ne $command) {
        $command.Dispose()
    }
    if ($null -ne $opened) {
        $opened.Connection.Close()
        $opened.Connection.Dispose()
    }
}

$payload = [ordered]@{
    schema_version = 1
    role = $Role
    input_path = $input
    table = $TableName
    provider = $providerUsed
    row_count = $rowCount
    output_tsv = $output
    selected_columns = @($requestedColumns)
    source_filter = if ($Role -eq 'balance') { "tipo1 = R" } else { $null }
    generated_at = (Get-Date).ToString('o')
}
$payload | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $metadata -Encoding UTF8
