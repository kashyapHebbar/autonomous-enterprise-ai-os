import { createContext, useContext, useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowRight, Eye, EyeOff, LockKeyhole, LogOut, UserRoundPlus } from 'lucide-react';
import { api, ApiError, setIdentity } from '../api';
import { configurePreferences } from '../lib/uiPreferences';
import { ErrorBox, Loading } from './Ui';
import SignalGlobe from './SignalGlobe';
import type { UserSession } from '../types';

const Session = createContext<{ user: UserSession; accounts: boolean } | null>(null);
export const useSession = () => useContext(Session)!;

function resetWorkspace() {
  try {
    window.localStorage.setItem('aeai-account-event', String(Date.now()));
  } catch {
    /* Storage disabled. */
  }
  window.location.replace('/app/');
}

function Login() {
  const [join, setJoin] = useState(false);
  const [visible, setVisible] = useState(false);
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const body = Object.fromEntries(new FormData(event.currentTarget));
    setError(undefined);
    setBusy(true);
    try {
      await api.signIn(join, body);
      resetWorkspace();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }
  return (
    <main className="sign-in-page">
      <section className="sign-in-layout">
        <div className="identity-hero">
          <div className="login-brand">
            <img src="/app/aeai.svg" width="40" height="40" alt="" />
            AEAI <span>OS</span>
          </div>
          <h2>
            From business questions to <em>verified findings.</em>
          </h2>
          <SignalGlobe />
        </div>
        <form onSubmit={submit}>
          <div className="account-icon">
            <LockKeyhole size={21} />
          </div>
          <h1>{join ? 'Create your account' : 'Welcome back'}</h1>
          <p>
            {join
              ? 'Use a one-time invitation and choose a username of at least 3 characters.'
              : 'Sign in to your investigation workspace.'}
          </p>
          {join && (
            <label>
              Invitation code
              <input
                type="password"
                required
                minLength={32}
                maxLength={100}
                autoComplete="off"
                name="invitation"
                placeholder="Paste your invitation code"
              />
            </label>
          )}
          <label>
            Username
            <input
              name="username"
              placeholder="Your username"
              required
              pattern="[a-zA-Z0-9_.@\-]{3,80}"
              minLength={3}
              maxLength={80}
              autoCapitalize="none"
              autoComplete="username"
            />
          </label>
          <label>
            Password
            <div className="password-control">
              <input
                name="password"
                type={visible ? 'text' : 'password'}
                required
                minLength={12}
                maxLength={256}
                placeholder={join ? 'At least 12 characters' : 'Your password'}
                autoComplete={join ? 'new-password' : 'current-password'}
              />
              <button
                aria-label={visible ? 'Hide password' : 'Show password'}
                type="button"
                onClick={() => setVisible(!visible)}
              >
                {visible ? <EyeOff size={17} /> : <Eye size={17} />}
              </button>
            </div>
          </label>
          {!!error && <ErrorBox error={error} />}
          <button className="login-submit" disabled={busy}>
            {busy ? 'Please wait…' : join ? 'Create account' : 'Sign in'} <ArrowRight size={17} />
          </button>
          <button
            className="login-switch"
            type="button"
            disabled={busy}
            onClick={() => {
              setJoin(!join);
              setError(undefined);
              setVisible(false);
            }}
          >
            {join ? 'Already have an account? Sign in' : 'Have an invitation? Create account'}
          </button>
        </form>
      </section>
    </main>
  );
}

export function SessionGate({ children }: { children: ReactNode }) {
  const client = useQueryClient();
  const [expired, setExpired] = useState(false);
  const mode = useQuery({
    queryKey: ['auth-mode'],
    queryFn: api.authMode,
    retry: false,
    staleTime: Infinity,
  });
  const accounts = mode.data?.mode === 'session';
  const me = useQuery({
    queryKey: ['me'],
    queryFn: api.me,
    retry: false,
    enabled: !!mode.data && !expired,
    refetchInterval: accounts ? 30000 : false,
  });
  useEffect(() => {
    const close = () => {
      setExpired(true);
      setIdentity(null);
      client.clear();
    };
    const changed = (e: StorageEvent) => {
      if (e.key === 'aeai-account-event') window.location.replace('/app/');
    };
    const restore = (e: PageTransitionEvent) => {
      if (e.persisted) window.location.reload();
    };
    window.addEventListener('aeai:expired', close);
    window.addEventListener('storage', changed);
    window.addEventListener('pageshow', restore);
    return () => {
      window.removeEventListener('aeai:expired', close);
      window.removeEventListener('storage', changed);
      window.removeEventListener('pageshow', restore);
    };
  }, [client]);
  if (expired || (accounts && me.error instanceof ApiError && me.error.status === 401)) return <Login />;
  if (mode.error || me.error)
    return (
      <main className="sign-in-page">
        <div>
          <ErrorBox error={mode.error || me.error} />
          <button className="btn" onClick={() => window.location.reload()}>
            Retry connection
          </button>
        </div>
      </main>
    );
  if (!me.data) return <Loading label="Opening workspace…" />;
  setIdentity(me.data.user_id);
  configurePreferences(accounts ? me.data.user_id : '');
  return <Session.Provider value={{ user: me.data, accounts }}>{children}</Session.Provider>;
}

export function AccountControls() {
  const { user, accounts } = useSession();
  const [invite, setInvite] = useState('');
  const [error, setError] = useState<unknown>();
  const [busy, setBusy] = useState(false);
  if (!accounts) return null;
  async function act(logout: boolean) {
    setError(undefined);
    setBusy(true);
    try {
      if (logout) {
        await api.signOut();
        resetWorkspace();
      } else setInvite((await api.invite()).invitation);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="panel user-access">
      <div>
        <h2>{user.name || user.user_id}</h2>
        <p>
          Workspace · {user.organization_id} / {user.active_workspace_id}
        </p>
      </div>
      {user.permissions.includes('administer') && (
        <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => act(false)}>
          <UserRoundPlus size={16} />
          Create invitation
        </button>
      )}
      <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => act(true)}>
        <LogOut size={16} />
        Sign out
      </button>
      {invite && (
        <div className="invitation">
          <p>Share privately. This one-time code creates a separate workspace and expires in 24 hours.</p>
          <input aria-label="Invitation code" readOnly value={invite} onFocus={(e) => e.target.select()} />
          <button className="btn btn-secondary" onClick={() => setInvite('')}>
            Hide
          </button>
        </div>
      )}
      {!!error && <ErrorBox error={error} />}
    </section>
  );
}
