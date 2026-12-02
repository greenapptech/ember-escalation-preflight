import express from 'express';
import { execFile } from 'child_process';
import fs from 'fs';
import os from 'os';
import path from 'path';
import { promisify } from 'util';
import { createServer as createViteServer } from 'vite';

const execFileAsync = promisify(execFile);
const PORT = 3000;

async function runPythonCli(cmd: string, payloadObj: Record<string, unknown> = {}): Promise<unknown> {
  const tmpFile = path.join(
    os.tmpdir(),
    `preflight_payload_${Date.now()}_${Math.random().toString(36).slice(2)}.json`
  );
  await fs.promises.writeFile(tmpFile, JSON.stringify(payloadObj), 'utf-8');
  try {
    const pythonBin = process.env.PYTHON_BIN || (process.platform === 'win32' ? 'python' : 'python3');
    const { stdout } = await execFileAsync(
      pythonBin,
      ['-m', 'app.main', cmd, '--payload-file', tmpFile],
      {
        cwd: process.cwd(),
        maxBuffer: 25 * 1024 * 1024,
        env: { ...process.env },
      }
    );
    const trimmed = stdout.trim();
    const lastLine = trimmed.split('\n').pop() || '{}';
    return JSON.parse(lastLine);
  } finally {
    await fs.promises.unlink(tmpFile).catch(() => {});
  }
}

interface BatchJobState {
  id: string;
  status: 'running' | 'completed' | 'failed';
  started_at: string;
  report: unknown | null;
  error?: string;
}

const batchJobs = new Map<string, BatchJobState>();

async function startServer() {
  const app = express();
  app.use(express.json({ limit: '50mb' }));
  app.use(express.urlencoded({ extended: true, limit: '50mb' }));

  // GET /api/ledger — cumulative spend, remaining budget, and calls today
  app.get('/api/ledger', async (_req, res) => {
    try {
      const data = await runPythonCli('ledger');
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: String(err) });
    }
  });

  // POST /api/ledger/export — bundle traces + spend summary
  app.post('/api/ledger/export', async (_req, res) => {
    try {
      const data = await runPythonCli('export');
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: String(err) });
    }
  });

  // GET /api/fixtures — 15 hand-curated evaluation tickets & HARs
  app.get('/api/fixtures', async (_req, res) => {
    try {
      const data = await runPythonCli('fixtures');
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: String(err) });
    }
  });

  // GET /api/eval — read latest 15-ticket eval results or trigger run when refresh=1
  app.get('/api/eval', async (req, res) => {
    try {
      const resultsPath = path.join(process.cwd(), 'eval', 'results.json');
      const liveResultsPath = path.join(process.cwd(), 'eval', 'results_live.json');
      if (req.query.refresh !== '1') {
        const targetPath = fs.existsSync(resultsPath)
          ? resultsPath
          : fs.existsSync(liveResultsPath)
            ? liveResultsPath
            : null;
        if (targetPath) {
          const raw = await fs.promises.readFile(targetPath, 'utf-8');
          res.json(JSON.parse(raw));
          return;
        }
        res.json(null);
        return;
      }
      const data = await runPythonCli('eval');
      res.json(data);
    } catch (err) {
      res.status(500).json({ error: String(err) });
    }
  });

  // GET /api/batch-report — read latest batch_report.json
  app.get('/api/batch-report', async (_req, res) => {
    try {
      const reportPath = path.join(process.cwd(), 'batch_report.json');
      if (fs.existsSync(reportPath)) {
        const raw = await fs.promises.readFile(reportPath, 'utf-8');
        res.json(JSON.parse(raw));
        return;
      }
      res.json(null);
    } catch (err) {
      res.status(500).json({ error: String(err) });
    }
  });

  // POST /api/check — run Python Escalation Preflight agent on ticket + HAR
  app.post('/api/check', async (req, res) => {
    try {
      const { ticket_text, har_json, har_text, ticket_id, use_cache } = req.body || {};
      if (!ticket_text || typeof ticket_text !== 'string' || !ticket_text.trim()) {
        res.status(400).json({ error: 'ticket_text is required' });
        return;
      }
      const outcome = await runPythonCli('check', {
        ticket_text,
        har_json: har_json || har_text || {},
        ticket_id: ticket_id || `ticket-${Date.now().toString(36)}`,
        use_cache: Boolean(use_cache),
      });
      res.json(outcome);
    } catch (err) {
      res.status(500).json({ error: String(err) });
    }
  });

  // POST /api/batch — start a batch check over fixtures/scale or fixtures/eval
  app.post('/api/batch', async (req, res) => {
    try {
      const {
        fixtures_dir = 'fixtures/scale',
        concurrency = 16,
        limit = 100,
        no_cache = true,
        sync = true,
      } = req.body || {};

      const jobId = `batch-${Date.now().toString(36)}`;
      const job: BatchJobState = {
        id: jobId,
        status: 'running',
        started_at: new Date().toISOString(),
        report: null,
      };
      batchJobs.set(jobId, job);

      if (sync) {
        const report = await runPythonCli('batch', {
          fixtures_dir,
          concurrency: Number(concurrency),
          limit: Number(limit),
          no_cache: Boolean(no_cache),
        });
        job.status = 'completed';
        job.report = report;
        res.json(job);
        return;
      }

      runPythonCli('batch', {
        fixtures_dir,
        concurrency: Number(concurrency),
        limit: Number(limit),
        no_cache: Boolean(no_cache),
      })
        .then((report) => {
          job.status = 'completed';
          job.report = report;
        })
        .catch((err) => {
          job.status = 'failed';
          job.error = String(err);
        });

      res.json(job);
    } catch (err) {
      res.status(500).json({ error: String(err) });
    }
  });

  // GET /api/batch/:id — batch progress & metrics
  app.get('/api/batch/:id', (req, res) => {
    const job = batchJobs.get(req.params.id);
    if (!job) {
      res.status(404).json({ error: `Unknown batch job ${req.params.id}` });
      return;
    }
    res.json(job);
  });

  // Mount Vite middleware in development or static dist in production
  if (process.env.NODE_ENV !== 'production') {
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    const distPath = path.join(process.cwd(), 'dist');
    app.use(express.static(distPath));
    app.get('*', (_req, res) => {
      res.sendFile(path.join(distPath, 'index.html'));
    });
  }

  app.listen(PORT, '0.0.0.0', () => {
    console.log(`Escalation Preflight server listening on http://0.0.0.0:${PORT}`);
  });
}

startServer();
