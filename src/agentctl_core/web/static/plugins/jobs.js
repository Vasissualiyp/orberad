// The requests of the Plugins page: each change is a person's, some need a fresh sign-in, and the
// long ones are jobs that are asked about every second.

import { withStepUp } from '../login/stepup.js';

const POLL_MS = 1000;
const RESTART_LIMIT_MS = 120000;

/**
 * `progress` gets the running job, and null when it has ended.
 * @param {any} sdk @param {(job: any) => void} progress
 */
export function createJobs(sdk, progress) {
  let stopped = false;
  const following = new Set();
  const pause = () => new Promise((resolve) => setTimeout(resolve, POLL_MS));
  const read = (job) => sdk.api.get(`/api/plugins/jobs/${job.id}`);

  /** The marker of the person goes in the header only: these routes refuse it in the body. */
  const send = (path, body, via) =>
    withStepUp(async () => {
      const headers = { 'content-type': 'application/json' };
      const answer = await sdk.api.raw('POST', path, JSON.stringify(body), { headers, via });
      return answer.json();
    });

  /** @returns {Promise<any>} the ended job; null when the server no longer knows it */
  async function follow(job) {
    following.add(job.id);
    let found = job;
    try {
      while (!stopped && found.state === 'running') {
        progress(found);
        await pause();
        try {
          found = await read(found);
        } catch (error) {
          if (error.status === 404) return null;
        }
      }
      return stopped ? null : found;
    } finally {
      following.delete(job.id);
      progress(null);
    }
  }

  /**
   * Waits for the server of another epoch and reloads the page. The job itself is seldom seen to
   * end: the new server does not know it.
   * @returns {Promise<any>} only when it did not work: an error
   */
  async function restarted(job, epoch) {
    following.add(job.id);
    const until = Date.now() + RESTART_LIMIT_MS;
    try {
      while (!stopped && Date.now() < until) {
        progress(job);
        await pause();
        try {
          if ((await sdk.api.get('/api/session')).epoch !== epoch) {
            globalThis.location.reload();
            return null;
          }
          const found = await read(job);
          if (found.state === 'failed') return found.error;
        } catch {
          // the server is between two lives
        }
      }
      return stopped
        ? null
        : { code: '', text: 'The server has not come back. Reload the page later.' };
    } finally {
      following.delete(job.id);
      progress(null);
    }
  }

  return {
    send,
    follow,
    restarted,
    follows: (job) => following.has(job.id),
    stop() {
      stopped = true;
    },
  };
}
