/**
 * What a stage adds to the recording of its result: `STAGE_HOOKS[stage] = {onApproved?(ctx), onRecorded?(ctx)}`.
 * P2 has none; P3 adds them (plan's check of plan.json, review's rule for a branch review, retro's merge of the
 * candidate lessons).
 *
 *   onApproved(ctx)  runs before an approved result is applied, under the feature's lock; what it throws refuses the
 *                    result, and nothing is changed then
 *   onRecorded(ctx)  runs after any result is recorded (the transition stored, `runs/<runId>/result.json` written);
 *                    what it throws is reported (exit status 1), and the result stays recorded
 *
 * Both get the same ctx, `{home, repo, config, record, run, result, commit, paths, env, now}`: `repo` is the
 * repository's RepoInfo, `config` its configuration, `result` the result being recorded, `run` the run it ends,
 * `commit` the commit an approval is of (the worktree's HEAD, read once, which the gates judged and the record keeps;
 * undefined for any other outcome), so that a hook judges that commit and not HEAD, in the clone (`repo.clone`), which
 * has it, `paths` that run's StageArgs paths, `env` the environment the CLI's git runs with in the clone (never in the
 * worktree, whose git obeys what an agent configured), and `record` the feature's record as it is when the hook runs
 * (before the transition for onApproved, after it for onRecorded). `config` and `paths` are null for a result that is
 * no approval when the repository's configuration has problems.
 */
export const STAGE_HOOKS = {};
