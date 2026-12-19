import { AccountControls, useSession } from '../components/SessionGate';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  ArrowRight,
  BellRing,
  Check,
  Copy,
  Eye,
  Keyboard,
  Moon,
  MousePointer2,
  Palette,
  Settings2,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
} from 'lucide-react';
import { updateUiPrefs, useUiPrefs } from '../lib/uiPreferences';

export default function Settings() {
  const p = useUiPrefs();
  const { user } = useSession();
  const [copiedKey, setCopiedKey] = useState('');

  function copyValue(key: string, val: string) {
    void navigator.clipboard?.writeText(val);
    setCopiedKey(key);
    window.setTimeout(() => setCopiedKey(''), 1800);
  }

  return (
    <div className="page sota-page ux-settings-page">
      <header className="sota-head">
        <div className="sota-head-copy">
          <span className="sota-kicker">
            <Settings2 size={13} /> WORKSPACE &amp; IDENTITY PREFERENCES
          </span>
          <h1>Workspace settings</h1>
          <p className="sota-head-sub">
            Manage team invitations, cloud tenant identifiers, visual theme &amp; density, and keyboard
            ergonomics.
          </p>
        </div>
      </header>

      {/* Session Account & Invitation Controls */}
      <AccountControls />

      {/* Tenant Identifiers for Cloud Prefix Setup */}
      <section className="sota-card">
        <div className="sota-card-head">
          <div>
            <h2>Tenant &amp; cloud root identifiers</h2>
            <p>
              Use these exact IDs when configuring <code className="sota-mono">AEAI_CLOUD_ROOTS</code> for
              S3, GCS, or Azure Blob access
            </p>
          </div>
          <Link to="/data" className="text-action">
            Data &amp; Connectors <ArrowRight size={14} />
          </Link>
        </div>
        <div className="sota-card-body">
          <div className="sota-grid-3">
            <div
              style={{
                padding: '12px 14px',
                borderRadius: 11,
                background: 'var(--surface-soft)',
                border: '1px solid var(--border-soft)',
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: 8,
              }}
            >
              <div>
                <small style={{ color: 'var(--text-muted)', display: 'block', fontSize: 11.5 }}>
                  ORGANIZATION ID
                </small>
                <strong className="sota-mono">{user.organization_id}</strong>
              </div>
              <button
                type="button"
                className="btn btn-secondary"
                style={{ padding: '5px 10px', fontSize: 12 }}
                onClick={() => copyValue('org', user.organization_id)}
              >
                {copiedKey === 'org' ? <Check size={13} /> : <Copy size={13} />}
                {copiedKey === 'org' ? 'Copied' : 'Copy'}
              </button>
            </div>

            <div
              style={{
                padding: '12px 14px',
                borderRadius: 11,
                background: 'var(--surface-soft)',
                border: '1px solid var(--border-soft)',
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: 8,
              }}
            >
              <div>
                <small style={{ color: 'var(--text-muted)', display: 'block', fontSize: 11.5 }}>
                  ACTIVE WORKSPACE ID
                </small>
                <strong className="sota-mono">{user.active_workspace_id}</strong>
              </div>
              <button
                type="button"
                className="btn btn-secondary"
                style={{ padding: '5px 10px', fontSize: 12 }}
                onClick={() => copyValue('ws', user.active_workspace_id)}
              >
                {copiedKey === 'ws' ? <Check size={13} /> : <Copy size={13} />}
                {copiedKey === 'ws' ? 'Copied' : 'Copy'}
              </button>
            </div>

            <div
              style={{
                padding: '12px 14px',
                borderRadius: 11,
                background: 'var(--surface-soft)',
                border: '1px solid var(--border-soft)',
              }}
            >
              <small style={{ color: 'var(--text-muted)', display: 'block', fontSize: 11.5 }}>
                ASSIGNED ROLES
              </small>
              <strong>{user.roles.join(', ') || 'operator'}</strong>
            </div>
          </div>
        </div>
      </section>

      {/* Appearance & Ergonomics */}
      <div className="sota-grid-2">
        <section className="sota-card">
          <div className="sota-card-head">
            <div>
              <h2>Appearance &amp; density</h2>
              <p>Saved locally per user profile in this browser</p>
            </div>
          </div>
          <div className="sota-card-body">
            <div className="ux-settings-content">
              <div className="ux-setting-heading">
                <Palette size={18} />
                <span>
                  <strong>Color theme</strong>
                  <small>Switch between high-contrast dark and clean daylight surfaces.</small>
                </span>
              </div>
              <div className="ux-choice-row">
                <button
                  type="button"
                  className={p.theme === 'dark' ? 'ux-choice-active' : ''}
                  aria-pressed={p.theme === 'dark'}
                  onClick={() => updateUiPrefs({ theme: 'dark' })}
                >
                  <Moon size={17} /> Dark
                </button>
                <button
                  type="button"
                  className={p.theme === 'light' ? 'ux-choice-active' : ''}
                  aria-pressed={p.theme === 'light'}
                  onClick={() => updateUiPrefs({ theme: 'light' })}
                >
                  <Sun size={17} /> Light
                </button>
              </div>

              <div className="ux-setting-heading">
                <SlidersHorizontal size={18} />
                <span>
                  <strong>Display density</strong>
                  <small>Adjust padding in tables, KPI strips, and triage lists.</small>
                </span>
              </div>
              <div className="ux-choice-row">
                <button
                  type="button"
                  className={p.density === 'comfortable' ? 'ux-choice-active' : ''}
                  aria-pressed={p.density === 'comfortable'}
                  onClick={() => updateUiPrefs({ density: 'comfortable' })}
                >
                  Comfortable
                </button>
                <button
                  type="button"
                  className={p.density === 'compact' ? 'ux-choice-active' : ''}
                  aria-pressed={p.density === 'compact'}
                  onClick={() => updateUiPrefs({ density: 'compact' })}
                >
                  Compact
                </button>
              </div>

              <label className="ux-setting-toggle">
                <span>
                  <MousePointer2 size={17} />
                  <span>
                    <strong>Interface animations</strong>
                    <small>Animate signal paths, transitions, and chart entrances.</small>
                  </span>
                </span>
                <input
                  type="checkbox"
                  role="switch"
                  checked={p.motion}
                  onChange={(e) => updateUiPrefs({ motion: e.target.checked })}
                />
              </label>
            </div>
          </div>
        </section>

        <section className="sota-card">
          <div className="sota-card-head">
            <div>
              <h2>Navigation, shortcuts &amp; governance</h2>
              <p>Sidebar scope and quick administrative links</p>
            </div>
          </div>
          <div className="sota-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <label className="ux-setting-toggle">
              <span>
                <Eye size={17} />
                <span>
                  <strong>Show advanced pages</strong>
                  <small>Expose Governance &amp; Approvals and System Telemetry in the sidebar.</small>
                </span>
              </span>
              <input
                type="checkbox"
                role="switch"
                checked={p.advanced}
                onChange={(e) => updateUiPrefs({ advanced: e.target.checked })}
              />
            </label>

            <div className="sota-callout">
              <Keyboard size={17} />
              <div>
                <strong style={{ display: 'block', color: 'var(--text)' }}>Global command palette</strong>
                <span>
                  Press <kbd>⌘ K</kbd> (Mac) or <kbd>Ctrl K</kbd> (Windows/Linux) anywhere to jump across
                  pages, runs, risk cases, or theme actions. Press <kbd>Esc</kbd> to close any drawer.
                </span>
              </div>
            </div>

            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', marginTop: 'auto' }}>
              <Link className="btn btn-secondary" to="/usage">
                <Activity size={15} /> AI FinOps &amp; Usage <ArrowRight size={14} />
              </Link>
              <Link className="btn btn-secondary" to="/governance">
                <ShieldCheck size={15} /> Governance &amp; Approvals <ArrowRight size={14} />
              </Link>
              <span className="sota-chip" style={{ padding: '7px 11px' }}>
                <BellRing size={13} /> Top-bar bell tracks live attention items
              </span>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
