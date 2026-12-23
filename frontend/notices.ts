import { readFileSync, readdirSync } from 'node:fs';
import type { Plugin } from 'vite';

// Retain the notices shipped with browser dependencies in production builds.
export function notices(): Plugin {
  return {
    name: 'frontend-notices',
    apply: 'build',
    generateBundle() {
      const text = (path: string) => readFileSync(path, 'utf8').trim();
      const lock = JSON.parse(text('package-lock.json'));
      const sections: string[] = [];
      for (const path of Object.keys(lock.packages).sort()) {
        const pkg = lock.packages[path];
        if (!path || pkg.dev || pkg.optional) continue;
        const name = path.split('node_modules/').pop();
        sections.push(name + ' ' + pkg.version + ' (' + pkg.license + ')');
        if (name === 'victory-vendor') {
          sections.push(
            'Author: Formidable. ' +
              text(path + '/README.md')
                .split('## Licenses')
                .at(-1),
          );
          const vendor = path + '/lib-vendor';
          for (const dir of readdirSync(vendor).sort()) {
            sections.push(dir + '\n' + text(vendor + '/' + dir + '/LICENSE'));
          }
        } else {
          const files = readdirSync(path).filter((file) =>
            /^(license|licence|copying|notice)(\.|$)/i.test(file),
          );
          if (!files.length) throw new Error('Missing license file for ' + name);
          for (const file of files) sections.push(text(path + '/' + file));
        }
      }
      this.emitFile({ type: 'asset', fileName: 'third-party-notices.txt', source: sections.join('\n\n') });
    },
  };
}
