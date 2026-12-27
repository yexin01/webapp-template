/**
 * A stand-in for Clerk on this machine: it lets a made-up person sign in without an account.
 *
 * The app and its API run as they are and check every session token as they always do, with the public key in
 * CLERK_JWT_KEY. Only the holder of the private key differs: here it is a pair made for one run and kept in memory.
 * Clerk's own script and components run too, and ask this file what they would ask Clerk:
 * - its Frontend API, under PATH on the app's own origin (NEXT_PUBLIC_CLERK_PROXY_URL, a setting of Clerk's SDK);
 * - its Backend API, which the Python API asks for a person's organizations (CLERK_API_URL).
 *
 * Nothing here is part of an application made from the template, and nothing of the app knows this file.
 */
import { generateKeyPairSync, sign } from "node:crypto";

export const PATH = "/__clerk";
const FRONTEND_API = "clerk.demo.invalid"; // a name nobody can register (RFC 2606), and nothing asks for it
export const PUBLISHABLE_KEY = `pk_test_${Buffer.from(`${FRONTEND_API}$`).toString("base64")}`;
const TOKEN_LIFE = 600;
const encoded = (value) => Buffer.from(JSON.stringify(value)).toString("base64url");
const list = (data) => ({ response: { data, total_count: data.length }, client: null });

/** One person: `{ id, first, last, email, organizations: [{ id, name, slug, role, members }] }`. */
export class Account {
  constructor(person) {
    Object.assign(this, person);
    this.since = Date.UTC(2026, 8, 1); // the day this person joined
    this.session = `sess_${person.id.slice(5)}`;
    this.active = person.organizations[0]?.id ?? null;
  }

  /** A session token as Clerk writes them (version 2). */
  token({ origin, privateKey }, active = this.active) {
    const now = Math.floor(Date.now() / 1000);
    const org = this.organizations.find(({ id }) => id === active);
    const head = encoded({ alg: "RS256", cat: "cl_B7d4PD111AAA", kid: "ins_demo", typ: "JWT" });
    const claims = encoded({
      azp: origin,
      exp: now + TOKEN_LIFE,
      fva: [0, -1],
      iat: now,
      iss: `https://${FRONTEND_API}`,
      nbf: now - 5,
      ...(org && { o: { id: org.id, rol: org.role, slg: org.slug } }),
      sid: this.session,
      sts: "active",
      sub: this.id,
      v: 2,
    });
    return `${head}.${claims}.${sign("RSA-SHA256", Buffer.from(`${head}.${claims}`), privateKey).toString("base64url")}`;
  }

  get card() {
    const { id, first, last, email } = this;
    return { user_id: id, first_name: first, last_name: last, identifier: email, image_url: portrait(id), has_image: true };
  }

  get times() {
    return { created_at: this.since, updated_at: this.since };
  }

  memberships() {
    return this.organizations.map(({ id, name, slug, role, members }) => ({
      object: "organization_membership",
      id: `orgmem_${id.slice(4)}`,
      role: `org:${role}`,
      role_name: role === "admin" ? "Admin" : "Member",
      permissions: role === "admin" ? ["org:sys_memberships:read", "org:sys_memberships:manage"] : [],
      public_metadata: {},
      public_user_data: this.card,
      organization: {
        object: "organization",
        id,
        name,
        slug,
        image_url: portrait(id),
        has_image: true,
        public_metadata: {},
        members_count: members,
        pending_invitations_count: 0,
        admin_delete_enabled: false,
        max_allowed_memberships: 5,
        ...this.times,
      },
      ...this.times,
    }));
  }

  user() {
    return {
      object: "user",
      ...this.card,
      id: this.id,
      username: null,
      primary_email_address_id: "idn_demo",
      primary_phone_number_id: null,
      primary_web3_wallet_id: null,
      password_enabled: true,
      two_factor_enabled: false,
      totp_enabled: false,
      backup_code_enabled: false,
      create_organization_enabled: false,
      delete_self_enabled: false,
      public_metadata: {},
      unsafe_metadata: {},
      last_sign_in_at: this.since,
      email_addresses: [
        {
          object: "email_address",
          id: "idn_demo",
          email_address: this.email,
          linked_to: [],
          verification: { status: "verified", strategy: "email_code", attempts: 1, expire_at: null },
        },
      ],
      phone_numbers: [],
      web3_wallets: [],
      external_accounts: [],
      enterprise_accounts: [],
      passkeys: [],
      organization_memberships: this.memberships(),
      ...this.times,
    };
  }

  sessionObject(issuer) {
    const now = Date.now();
    return {
      object: "session",
      id: this.session,
      status: "active",
      expire_at: now + 6e8,
      abandon_at: now + 2e9,
      last_active_at: now,
      last_active_organization_id: this.active,
      last_active_token: { object: "token", jwt: this.token(issuer) },
      actor: null,
      tasks: null,
      factor_verification_age: [0, -1],
      public_user_data: this.card,
      user: this.user(),
      ...this.times,
    };
  }
}

const portrait = (id) => `${PATH}/portraits/${id}.svg`;
const off = { enabled: false, required: false, verifications: [], first_factors: [], second_factors: [], verify_at_sign_up: false };
const email = { ...off, enabled: true, required: true, used_for_first_factor: true, first_factors: ["email_code"], verifications: ["email_code"], verify_at_sign_up: true };

/** The instance's settings, as Clerk's script asks for them once a page. */
function environment(name) {
  const home = Object.fromEntries(
    ["after_sign_in", "after_sign_up", "after_sign_out_all", "after_sign_out_one", "after_switch_session", "home", "user_profile", "organization_profile", "create_organization", "after_leave_organization", "after_create_organization"].map((key) => [`${key}_url`, "/"]),
  );
  return {
    object: "environment",
    id: "env_demo",
    auth_config: { object: "auth_config", id: "aconf_demo", single_session_mode: true, claimed_at: null, reverification: false },
    api_keys_settings: { user_api_keys_enabled: false, orgs_api_keys_enabled: false },
    commerce_settings: {
      billing: { stripe_publishable_key: null, organization: { enabled: false, has_paid_plans: false }, user: { enabled: false, has_paid_plans: false } },
    },
    protect_config: { object: "protect_config", id: "protect_demo", loaders: [] },
    maintenance_mode: false,
    display_config: {
      ...home,
      object: "display_config",
      id: "display_config_demo",
      application_name: name,
      branded: false,
      instance_environment_type: "production",
      show_devmode_warning: false,
      preferred_sign_in_strategy: "otp",
      sign_in_url: "/sign-in",
      sign_up_url: "/sign-up",
      captcha_public_key: null,
      captcha_widget_type: null,
      captcha_public_key_invisible: null,
      captcha_provider: "turnstile",
      captcha_oauth_bypass: [],
      theme: { general: { color: "#3b3bd1" }, buttons: {}, accounts: {} },
    },
    organization_settings: {
      enabled: true,
      max_allowed_memberships: 5,
      force_organization_selection: false,
      actions: { admin_delete: false },
      domains: { enabled: false, enrollment_modes: [], default_role: null },
      slug: { disabled: false },
      organization_creation_defaults: { enabled: false },
    },
    user_settings: {
      attributes: {
        ...Object.fromEntries(["phone_number", "username", "web3_wallet", "authenticator_app", "backup_code", "passkey", "ticket", "password", "first_name", "last_name"].map((key) => [key, off])),
        email_address: email,
      },
      actions: { delete_self: false, create_organization: false },
      social: {},
      enterprise_sso: { enabled: false, self_serve_sso: false },
      sign_in: { second_factor: { required: false, enabled: false } },
      sign_up: { allowlist_only: false, progressive: true, captcha_enabled: false, mode: "public", legal_consent_enabled: false },
      password_settings: { min_length: 8, max_length: 72 },
      passkey_settings: { allow_autofill: false, show_sign_in_button: false },
      username_settings: { min_length: 4, max_length: 64 },
    },
  };
}

/**
 * The stand-in for one run. `origin`: the app's address in the browser. `accounts`: who exists; the first one is signed
 * in at the start. `name`: the application's name. `script(package, file)`: the bytes of a file Clerk serves.
 */
export function standIn({ origin, accounts, name, script, portraits, log = () => {} }) {
  const { publicKey, privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const issuer = { origin, privateKey };
  let signedIn = accounts[0];
  const client = () => ({
    object: "client",
    id: "client_demo",
    sessions: signedIn ? [signedIn.sessionObject(issuer)] : [],
    sign_in: null,
    sign_up: null,
    last_active_session_id: signedIn?.session ?? null,
    last_authentication_strategy: null,
    cookie_expires_at: null,
    captcha_bypass: false,
    created_at: accounts[0].since,
    updated_at: accounts[0].since,
  });

  /** The answer of Clerk's Frontend API, or undefined where the demo has none. */
  function answer(method, path, form) {
    if (path === "/environment") return environment(name);
    if (path === "/dev_browser") return { id: "dvb_demo" };
    if (method === "DELETE" && (path === "/client" || path === "/client/sessions")) signedIn = null; // signing out
    if (path === "/client" || path === "/client/sessions") return { response: client(), client: null };
    if (path === "/client/sign_ins" && method === "POST") {
      // Whatever address is typed: there is one person to be.
      signedIn = accounts[0];
      return {
        response: { object: "sign_in_attempt", id: "sia_demo", status: "complete", identifier: signedIn.email, created_session_id: signedIn.session, supported_first_factors: [], supported_second_factors: null, first_factor_verification: null, second_factor_verification: null, user_data: null },
        client: client(),
      };
    }
    const session = /^\/client\/sessions\/[^/]+\/(\w+)/.exec(path)?.[1];
    if (session && signedIn) {
      const organization = form.get("active_organization_id") ?? form.get("organization_id");
      if (session === "touch" || session === "tokens") if (organization !== null) signedIn.active = organization || null;
      if (session === "tokens") return { object: "token", jwt: signedIn.token(issuer) };
      if (session === "touch") return { response: signedIn.sessionObject(issuer), client: client() };
      if (session === "remove" || session === "end") {
        const ended = { ...signedIn.sessionObject(issuer), status: session === "end" ? "ended" : "removed" };
        signedIn = null;
        return { response: ended, client: client() };
      }
    }
    if (path === "/me/organization_memberships") return list(signedIn?.memberships() ?? []);
    if (/^\/me\/organization_(invitations|suggestions)$/.test(path)) return list([]);
    const [, organization, what] = /^\/organizations\/(\w+)\/(memberships|invitations|roles)$/.exec(path) ?? [];
    if (what && method === "GET" && signedIn) {
      const members = accounts.flatMap((one) => one.memberships()).filter((one) => one.organization.id === organization);
      return list(what === "memberships" ? members : []);
    }
    return undefined;
  }

  return {
    publicKey: publicKey.export({ type: "spki", format: "pem" }),
    /** A person's token for a call to the API. */
    token: (account, organization) => account.token(issuer, organization),

    /** The Cookie header with the session of whoever is signed in, whatever the browser sent. */
    cookies(header = "") {
      const others = header.split(/;\s*/).filter((one) => one && !/^__(session|client_uat|clerk_db_jwt|refresh)(_[\w-]+)?=/.test(one));
      const session = signedIn && `__session=${signedIn.token(issuer)}`;
      return [...others, "__clerk_db_jwt=dvb_demo", `__client_uat=${signedIn ? Math.floor(signedIn.since / 1000) : 0}`, session].filter(Boolean).join("; ");
    },

    /** Answers a request under PATH. */
    async frontend(request, response) {
      const url = new URL(request.url, origin);
      const path = url.pathname.slice(PATH.length);
      const send = (status, type, body) => response.writeHead(status, { "content-type": type, "cache-control": "no-store" }).end(body);
      const file = /^\/npm\/@clerk\/(clerk-js|ui)@[^/]+\/dist\/([\w.-]+\.js)$/.exec(path);
      if (file) {
        const source = await script(file[1], file[2]).catch(() => undefined);
        return source ? send(200, "text/javascript; charset=utf-8", source) : send(404, "text/plain", "not found\n");
      }
      const drawn = /^\/portraits\/(\w+)\.svg$/.exec(path);
      if (drawn) return send(200, "image/svg+xml", portraits(drawn[1]));
      let body = "";
      for await (const chunk of request) body += chunk;
      // Clerk's script sends a DELETE as a POST that names it. A GET stays one: a link can make it.
      const method = (request.method === "POST" && url.searchParams.get("_method")) || request.method;
      const found = answer(method, path.replace(/^\/v1/, ""), new URLSearchParams(body));
      log(`${method} ${path} ${found ? 200 : 422}`);
      if (found) return send(200, "application/json", JSON.stringify(found));
      const message = "The demo has no answer for this: it is a page of Clerk's own and needs an account.";
      return send(422, "application/json", JSON.stringify({ errors: [{ code: "demo", message, long_message: message }] }));
    },

    /** Answers the Python API: /v1/users/<id> and /v1/users/<id>/organization_memberships. */
    backend(request, response) {
      const [, , , id, what] = request.url.split("?")[0].split("/");
      const account = accounts.find((one) => one.id === id);
      const found = what
        ? { data: account?.memberships(), total_count: account?.organizations.length }
        : { object: "user", id, banned: false, locked: false };
      const missing = { errors: [{ code: "resource_not_found", message: "not found" }] };
      response.writeHead(account ? 200 : 404, { "content-type": "application/json" }).end(JSON.stringify(account ? found : missing));
    },
  };
}
