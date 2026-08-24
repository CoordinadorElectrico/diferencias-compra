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
    [string] $MetadataJson,

    [int] $ProgressEvery = 250000
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding

function Quote-Identifier {
    param([Parameter(Mandatory = $true)][string] $Name)
    return '[' + $Name.Replace(']', ']]') + ']'
}

function Resolve-AccessProvider {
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
            $connection.Close()
            $connection.Dispose()
            return $provider
        }
        catch {
            $errors += ('{0}: {1}' -f $provider, $_.Exception.Message)
            $connection.Dispose()
        }
    }

    throw ('No fue posible abrir {0}. {1}' -f $Path, ($errors -join ' | '))
}

function Get-AccessColumns {
    param(
        [Parameter(Mandatory = $true)][string] $ConnectionString,
        [Parameter(Mandatory = $true)][string] $QuotedTable
    )

    $connection = New-Object System.Data.OleDb.OleDbConnection($ConnectionString)
    $command = $null
    $reader = $null
    try {
        $connection.Open()
        $command = $connection.CreateCommand()
        $command.CommandText = "SELECT * FROM $QuotedTable WHERE 1 = 0"
        $command.CommandTimeout = 0
        $reader = $command.ExecuteReader()
        $schemaTable = $reader.GetSchemaTable()
        if ($null -eq $schemaTable) {
            throw "No fue posible obtener el schema de $QuotedTable."
        }
        return @(
            $schemaTable.Rows |
                Sort-Object { [int]$_.ColumnOrdinal } |
                ForEach-Object { [string]$_.ColumnName }
        )
    }
    finally {
        if ($null -ne $reader) {
            $reader.Close()
            $reader.Dispose()
        }
        if ($null -ne $command) {
            $command.Dispose()
        }
        if ($null -ne $connection) {
            $connection.Close()
            $connection.Dispose()
        }
    }
}

if (-not ('DiferenciasCompra.Historical.AccessTsvExporter' -as [type])) {
    $csharp = @'
using System;
using System.Data;
using System.Data.OleDb;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text;

namespace DiferenciasCompra.Historical
{
    public sealed class AccessExportResult
    {
        public long RowCount { get; set; }
        public long BytesWritten { get; set; }
        public double ElapsedSeconds { get; set; }
    }

    public static class AccessTsvExporter
    {
        private const int BufferSize = 1024 * 1024;

        public static AccessExportResult Export(
            string connectionString,
            string sql,
            string outputPath,
            int progressEvery)
        {
            var timer = Stopwatch.StartNew();
            long rowCount = 0;

            using (var connection = new OleDbConnection(connectionString))
            using (var command = connection.CreateCommand())
            {
                command.CommandText = sql;
                command.CommandTimeout = 0;
                connection.Open();

                using (var reader = command.ExecuteReader(CommandBehavior.SequentialAccess))
                using (var stream = new FileStream(
                    outputPath,
                    FileMode.Create,
                    FileAccess.Write,
                    FileShare.Read,
                    BufferSize,
                    FileOptions.SequentialScan))
                using (var writer = new StreamWriter(
                    stream,
                    new UTF8Encoding(false),
                    BufferSize))
                {
                    writer.NewLine = "\n";
                    var rowBuilder = new StringBuilder(4096);
                    var values = new object[reader.FieldCount];

                    rowBuilder.Append("__source_row_number");
                    for (int index = 0; index < reader.FieldCount; index++)
                    {
                        rowBuilder.Append('\t');
                        AppendField(rowBuilder, reader.GetName(index));
                    }
                    writer.WriteLine(rowBuilder.ToString());

                    while (reader.Read())
                    {
                        rowCount++;
                        reader.GetValues(values);
                        rowBuilder.Clear();
                        rowBuilder.Append(rowCount.ToString(CultureInfo.InvariantCulture));

                        for (int index = 0; index < values.Length; index++)
                        {
                            rowBuilder.Append('\t');
                            AppendField(rowBuilder, FormatValue(values[index]));
                        }

                        writer.WriteLine(rowBuilder.ToString());

                        if (progressEvery > 0 && rowCount % progressEvery == 0)
                        {
                            Console.WriteLine(
                                "PROGRESS rows=" + rowCount.ToString(CultureInfo.InvariantCulture) +
                                " elapsed_seconds=" + timer.Elapsed.TotalSeconds.ToString("0.0", CultureInfo.InvariantCulture));
                        }
                    }

                    writer.Flush();
                }
            }

            timer.Stop();
            var info = new FileInfo(outputPath);
            return new AccessExportResult
            {
                RowCount = rowCount,
                BytesWritten = info.Exists ? info.Length : 0,
                ElapsedSeconds = timer.Elapsed.TotalSeconds
            };
        }

        private static string FormatValue(object value)
        {
            if (value == null || value == DBNull.Value)
            {
                return string.Empty;
            }
            if (value is DateTime)
            {
                var dateTime = (DateTime)value;
                return dateTime.ToString(
                    "yyyy-MM-ddTHH:mm:ss.fffffff",
                    CultureInfo.InvariantCulture);
            }
            if (value is byte[])
            {
                return Convert.ToBase64String((byte[])value);
            }
            var formattable = value as IFormattable;
            if (formattable != null)
            {
                return formattable.ToString(null, CultureInfo.InvariantCulture);
            }
            return Convert.ToString(value, CultureInfo.InvariantCulture) ?? string.Empty;
        }

        private static void AppendField(StringBuilder builder, string value)
        {
            if (value == null)
            {
                return;
            }

            var requiresQuotes = value.IndexOfAny(new[] { '\t', '\r', '\n', '"' }) >= 0;
            if (!requiresQuotes)
            {
                builder.Append(value);
                return;
            }

            builder.Append('"');
            foreach (var character in value)
            {
                if (character == '"')
                {
                    builder.Append("\"\"");
                }
                else
                {
                    builder.Append(character);
                }
            }
            builder.Append('"');
        }
    }
}
'@

    Add-Type -TypeDefinition $csharp -Language CSharp -ReferencedAssemblies @(
        'System.dll',
        'System.Data.dll'
    )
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
$providerUsed = Resolve-AccessProvider -Path $input
$connectionString = (
    'Provider={0};Data Source={1};Persist Security Info=False;Mode=Read;' -f
    $providerUsed,
    $input
)
$table = Quote-Identifier -Name $TableName
$actualColumns = Get-AccessColumns -ConnectionString $connectionString -QuotedTable $table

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
            'La tabla {0} no resuelve unívocamente la columna {1}. Matches={2}' -f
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

Write-Host (
    'ENGINE compiled_csharp_stream_v2 | role={0} | table={1} | input={2}' -f
    $Role,
    $TableName,
    $input
)
$result = [DiferenciasCompra.Historical.AccessTsvExporter]::Export(
    $connectionString,
    $sql,
    $output,
    $ProgressEvery
)
Write-Host (
    'COMPLETE rows={0} bytes={1} elapsed_seconds={2}' -f
    $result.RowCount,
    $result.BytesWritten,
    $result.ElapsedSeconds.ToString('0.000', [System.Globalization.CultureInfo]::InvariantCulture)
)

$payload = [ordered]@{
    schema_version = 2
    role = $Role
    input_path = $input
    table = $TableName
    provider = $providerUsed
    export_engine = 'compiled_csharp_stream_v2'
    row_count = [int64]$result.RowCount
    bytes_written = [int64]$result.BytesWritten
    elapsed_seconds = [double]$result.ElapsedSeconds
    output_tsv = $output
    selected_columns = @($requestedColumns)
    source_filter = if ($Role -eq 'balance') { 'tipo1 = R' } else { $null }
    generated_at = (Get-Date).ToString('o')
}
$payload | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $metadata -Encoding UTF8
