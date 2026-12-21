import { create as featureCreate } from "./feature.mjs";
import { help } from "./help.mjs";
import { init } from "./init.mjs";
import { intake, validate as intakeValidate } from "./intake.mjs";
import { brief as lessonsBrief, list as lessonsList, merge as lessonsMerge } from "./lessons.mjs";
import { lock } from "./lock.mjs";
import { status } from "./status.mjs";

/** Every command, in the order `factory help` lists them. A command group's module adds its commands here. */
export const COMMANDS = [help, init, intake, intakeValidate, featureCreate, status, lessonsList, lessonsBrief, lessonsMerge, lock];
