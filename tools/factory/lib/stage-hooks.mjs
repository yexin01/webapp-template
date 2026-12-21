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
 * Both get the same ctx, `{home, repo, config, record, run, result, paths, env, now}`: `repo` is the repository's
 * RepoInfo, `config` its configuration, `result` the result being recorded, `run` the run it ends, `paths` that
 * run's StageArgs paths, `env` the environment the CLI's git runs with, and `record` the feature's record as it is
 * when the hook runs (before the transition for onApproved, after it for onRecorded).
 */
export const STAGE_HOOKS = {};
