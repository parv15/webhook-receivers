'use client';

import { type FormEvent, useRef, useState } from 'react';
import { cssVars, RollButton } from './Roll';

export function LoginForm() {
  const [password, setPassword] = useState('');
  const [revealed, setRevealed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const field = useRef<HTMLInputElement>(null);

  const fail = (message: string) => {
    setError(message);
    const node = field.current;
    if (!node) return;
    node.classList.remove('shake');
    void node.offsetWidth;
    node.classList.add('shake');
    node.focus();
    node.select();
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    if (!password) {
      fail('Enter the dashboard password.');
      return;
    }
    setPending(true);
    try {
      const response = await fetch('/api/login', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ password }) });
      if (response.ok) {
        window.location.assign('/');
        return;
      }
      const body: unknown = await response.json().catch(() => null);
      fail(typeof body === 'object' && body !== null && 'error' in body && typeof body.error === 'string' ? body.error : 'Sign in failed. Try again.');
    } catch {
      fail('The dashboard did not answer. Try again.');
    }
    setPending(false);
  };

  return (
    <section className="band split">
      <div className="pane rise" style={cssVars({ '--d': 3 })}>
        <form className="form" noValidate onSubmit={submit}>
          <label>
            Password
            <span className="password-field">
              <input
                ref={field}
                name="password"
                type={revealed ? 'text' : 'password'}
                autoComplete="current-password"
                placeholder="Dashboard password"
                required
                // biome-ignore lint/a11y/noAutofocus: the password is the only field on the page
                autoFocus
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              <button type="button" className="reveal" aria-label={revealed ? 'Hide password' : 'Show password'} onClick={() => setRevealed((value) => !value)}>
                {revealed ? 'Hide' : 'Show'}
              </button>
            </span>
          </label>
          <p className="alert-error" role="alert" hidden={error === null}>
            {error}
          </p>
          <div className="nav">
            <span className="muted">Sessions last 12 hours.</span>
            <RollButton type="submit" className="btn-primary" text="Sign in" disabled={pending} />
          </div>
        </form>
      </div>

      <aside className="panel">
        <div className="lock-card rise" style={cssVars({ '--d': 4 })}>
          <span className="sphere" aria-hidden="true" />
          <div>
            <strong>Private data</strong>
            <p className="muted">This dashboard shows phone numbers and message text from your receiver.</p>
          </div>
        </div>
      </aside>
    </section>
  );
}
