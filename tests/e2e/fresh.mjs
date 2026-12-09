// A fresh desk for each section of run.mjs: the throwaway directories run.sh made (data,
// source clone, plan copy, the example's build directory, the config) put back as they were
// after the publish (run.sh's snapshot, PRISTINE), then a server of its own on a free port.
// So a section sees only its own setup, whatever ran before it, and runs alone (--only).
// The server binds port 0 itself and reports the port the system gave it: no other run started
// at the same time can take that port between choosing it and binding it.
import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

// cli: the review-desk command; pristine: run.sh's snapshot; places: {data, source, config}
export class FreshDesk {
  constructor({ cli, pristine, data, source, config }) {
    this.cli = cli;
    this.config = config;
    // snapshot entry -> the live place (the example's build directory only when run.sh kept one)
    this.pairs = [['data', data], ['src', source], ['plans', data + '-plans'], ['build', data + '-build']]
      .filter(([name]) => fs.existsSync(path.join(pristine, name)))
      .map(([name, live]) => [path.join(pristine, name) + '/', live + '/']);
    this.pristineConfig = path.join(pristine, 'config.json');
    this.server = null;
  }

  // put every place back (rsync: size and mtime to the nanosecond decide what is copied) and
  // start a server; the base URL. `edit(config)`: a section's change to the config it starts with
  async start(edit) {
    await this.stop();
    for (const [from, to] of this.pairs) execFileSync('rsync', ['-a', '--delete', '--modify-window=-1', from, to]);
    fs.copyFileSync(this.pristineConfig, this.config);
    if (edit) {
      const cfg = JSON.parse(fs.readFileSync(this.config, 'utf8'));
      edit(cfg);
      fs.writeFileSync(this.config, JSON.stringify(cfg, null, 1));
    }
    this.server = spawn(this.cli, ['--config', this.config, 'serve', '--port', '0', '--quiet'], { stdio: ['ignore', 'pipe', 'inherit'] });
    const exited = new Promise((resolve) => this.server.once('exit', (code) => resolve(code)));
    this.exited = exited;
    // the server's line "review desk on http://127.0.0.1:PORT/ ..." gives the port; its output passes on
    let seen = '';
    const port = await new Promise((resolve) => {
      this.server.stdout.on('data', (chunk) => {
        process.stdout.write(chunk);
        if (seen === null) return;
        seen += chunk.toString();
        const m = seen.match(/review desk on http:\/\/127\.0\.0\.1:(\d+)\//);
        if (m) { seen = null; resolve(Number(m[1])); }
      });
      exited.then(() => resolve(null));
      setTimeout(() => resolve(null), 30000);
    });
    if (!port) throw new Error('the desk server did not start (no port reported)');
    const base = `http://127.0.0.1:${port}`;
    for (let i = 0; i < 100; i++) {
      const up = await Promise.race([fetch(base + '/').then(() => true, () => false), exited.then(() => 'exited')]);
      if (up === true) return base;
      if (up === 'exited') break;
      await new Promise((r) => setTimeout(r, 100));
    }
    throw new Error(`the desk server did not answer on port ${port}`);
  }

  async stop() {
    if (!this.server) return;
    const server = this.server;
    this.server = null;
    if (server.exitCode === null && server.signalCode === null) {
      server.kill('SIGTERM');
      await this.exited;
    }
  }
}
