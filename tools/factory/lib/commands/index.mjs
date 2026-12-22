import { answer } from "./answer.mjs";
import { check } from "./check.mjs";
import { doctor } from "./doctor.mjs";
import { exec } from "./exec.mjs";
import { create as featureCreate } from "./feature.mjs";
import { help } from "./help.mjs";
import { init } from "./init.mjs";
import { intake, validate as intakeValidate } from "./intake.mjs";
import { brief as lessonsBrief, list as lessonsList, merge as lessonsMerge } from "./lessons.mjs";
import { lock } from "./lock.mjs";
import { permit } from "./permit.mjs";
import { record } from "./record.mjs";
import { start as runStart } from "./run.mjs";
import { shim } from "./shim.mjs";
import { status } from "./status.mjs";

/** Every command, in the order `factory help` lists them. A command group's module adds its commands here. */
export const COMMANDS = [help, init, intake, intakeValidate, featureCreate, status, runStart, check, record, answer, permit, exec, lessonsList, lessonsBrief, lessonsMerge, lock, doctor, shim];
