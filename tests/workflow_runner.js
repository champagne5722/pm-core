// Runs one expression or one github-script step of a workflow against a fake GitHub. Input and output are JSON.
const fs = require('fs');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const github_event = { event_name: input.event_name, actor: input.actor, run_id: input.run_id, run_attempt: input.run_attempt, event: input.payload };

if (input.mode === 'expression') {
  const run = new Function('github', 'steps', 'cancelled', `return (${input.code});`);
  process.stdout.write(JSON.stringify({ value: run(github_event, input.steps, () => false) ?? '' }));
} else {
  const state = input.state, outputs = {}, out = { failed: '', outputs, state };
  const fail = (status, message) => { throw Object.assign(new Error(message), { status }); };
  const need = (scope) => { if (!input.permissions.includes(scope)) fail(403, `Resource not accessible by integration (${scope})`); };
  const data = (value) => Promise.resolve({ data: value });
  const github = {
    paginate: async (call, args) => (await call(args)).data,
    rest: {
      pulls: {
        get: async () => { need('pull-requests'); if (state.heads?.length) state.pull.head.sha = state.heads.shift(); return data(state.pull); },
        listReviews: async () => { need('pull-requests'); return data(state.reviews); },
      },
      repos: { getCollaboratorPermissionLevel: async ({ username }) => username in state.permissions ? data({ permission: state.permissions[username] }) : fail(404, 'Not Found') },
      issues: {
        get: async () => data(state.issue),
        listComments: async () => data(state.comments),
        createComment: async ({ body }) => { state.comments.push({ id: state.comments.length + 1, user: { login: 'github-actions[bot]' }, body, created_at: '2026-12-20T00:00:00Z' }); },
        updateComment: async ({ comment_id, body }) => { state.comments.find(c => c.id === comment_id).body = body; },
      },
      actions: {
        // Each read may show a later moment, so a test can let a running check finish.
        listWorkflowRuns: async (args) => {
          need('actions');
          state.asked = args;
          if (state.moments?.length) state.runs = state.moments.shift();
          return data({ workflow_runs: state.runs.filter(r => r.event === args.event && r.head_sha === args.head_sha && r.path.endsWith('/' + args.workflow_id)) });
        },
        getWorkflowRun: async ({ run_id }) => {
          need('actions');
          if (state.moments?.length) state.runs = state.moments.shift();
          return data(state.runs.find(r => r.id === run_id));
        },
        listWorkflowRunArtifacts: async ({ run_id }) => { need('actions'); return data({ artifacts: state.artifacts?.[run_id] ?? [] }); },
        downloadArtifact: async ({ artifact_id }) => {
          need('actions');
          const found = Object.values(state.artifacts).flat().find(a => a.id === artifact_id);
          return data(Uint8Array.from(Buffer.from(found.zip, 'base64')).buffer);
        },
        reRunWorkflow: async ({ run_id }) => {
          need('actions: write');
          if (state.rerun_error) fail(403, state.rerun_error);
          if (state.overtaken) { state.moments = state.overtaken; delete state.overtaken; fail(403, 'This workflow is already running'); }
          if (state.runs.find(r => r.id === run_id).status !== 'completed') fail(403, 'This workflow is already running');
          (state.reruns ??= []).push(run_id);
        },
      },
    },
  };
  const core = { setOutput: (k, v) => { outputs[k] = String(v); }, setFailed: (m) => { out.failed = String(m); }, info: () => {}, warning: (m) => { out.warning = m; } };
  Object.assign(process.env, input.env);
  const AsyncFunction = (async () => {}).constructor;
  new AsyncFunction('github', 'context', 'core', 'require', 'setTimeout', input.code)(
    github, { repo: { owner: 'acme-org', repo: 'shop' }, payload: input.payload }, core, require, (done) => setImmediate(done))
    .catch((e) => { out.failed = e.message; })
    .then(() => process.stdout.write(JSON.stringify(out)));
}
