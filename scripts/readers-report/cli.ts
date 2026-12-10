import { loadConfig, ConfigError } from './config.ts';
import { SendError } from './sender.ts';
import { runReport } from './run.ts';

function parseArgs(argv: string[]): {
  configPath: string | null;
  now: number;
  dryRun: boolean;
  outDir: string | null;
} {
  let configPath: string | null = null;
  let now = Date.now();
  let dryRun = false;
  let outDir: string | null = null;

  for (let i = 0; i < argv.length; i++) {
    switch (argv[i]) {
      case '--config':
        i++;
        configPath = argv[i] ?? null;
        break;
      case '--now':
        i++;
        {
          const raw = argv[i];
          if (!raw) throw new Error('--now requires a value');
          const parsed = Date.parse(raw);
          if (isNaN(parsed)) throw new Error('--now must be a valid ISO date');
          now = parsed;
        }
        break;
      case '--dry-run':
        dryRun = true;
        break;
      case '--out-dir':
        i++;
        outDir = argv[i] ?? null;
        break;
      default:
        throw new Error(`unknown argument: ${argv[i]}`);
    }
  }

  if (!configPath) {
    configPath = process.env.GBRAIN_READERS_CONFIG ?? null;
  }

  return { configPath, now, dryRun, outDir };
}

async function main(): Promise<void> {
  let args: ReturnType<typeof parseArgs>;
  try {
    args = parseArgs(process.argv.slice(2));
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : String(err);
    process.stderr.write(msg + '\n');
    process.exit(2);
    return;
  }

  if (!args.configPath) {
    process.stderr.write('missing --config or GBRAIN_READERS_CONFIG\n');
    process.exit(2);
    return;
  }

  let config;
  try {
    config = loadConfig(args.configPath, process.env);
  } catch (err: unknown) {
    process.stderr.write(err instanceof ConfigError ? `config error: ${err.message}\n` : 'config error\n');
    process.exit(2);
    return;
  }

  if (args.dryRun) {
    config = {
      ...config,
      sender: {
        kind: 'file' as const,
        out_dir: args.outDir ?? config.sender.out_dir ?? './out',
      },
    };
  } else if (args.outDir) {
    config = {
      ...config,
      sender: {
        ...config.sender,
        out_dir: args.outDir,
      },
    };
  }

  try {
    await runReport(config, args.now);
    process.exit(0);
  } catch (err: unknown) {
    if (err instanceof SendError) {
      process.stderr.write('send failure\n');
      process.exit(3);
    }
    process.stderr.write('unexpected error\n');
    process.exit(1);
  }
}

if (import.meta.main) {
  main();
}
