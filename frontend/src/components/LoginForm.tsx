"use client";
// Log-in form (FR-8). Same pattern as SignupForm: the backend owns every rule; this form
// sends the fields and shows each error the backend returns (UX-DR33).
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "@/api/client";
import { errorsForFields } from "@/lib/errorsForFields";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { landingPath } from "@/lib/pages";
import type { components } from "@/api/schema";

// What both log-in routes answer: the "who am I" data, or the error envelope.
type LoginReply = {
  data?: components["schemas"]["MeResponse"];
  error?: components["schemas"]["ErrorEnvelope"];
};

const FIELDS = ["email", "password"] as const;
type Field = (typeof FIELDS)[number];
type FieldErrors = Partial<Record<Field, string>>;

const GENERAL_ERROR = "Something went wrong. Please try again.";

export function LoginForm() {
  const router = useRouter();
  const [values, setValues] = useState<Record<Field, string>>({ email: "", password: "" });
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [generalError, setGeneralError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inputs = useRef<Partial<Record<Field, HTMLInputElement | null>>>({});
  // Story 8.2: show "Demo log-in" only where the backend says it works. One frontend image
  // serves every site, so we ask at run time. On any error the button stays hidden.
  const [demoOn, setDemoOn] = useState(false);

  useEffect(() => {
    api
      .GET("/api/v1/demo")
      .then(({ data }) => setDemoOn(data?.enabled === true))
      .catch(() => setDemoOn(false));
  }, []);

  // After new field errors appear, move focus to the first field that has one.
  useEffect(() => {
    const first = FIELDS.find((name) => fieldErrors[name]);
    if (first) inputs.current[first]?.focus();
  }, [fieldErrors]);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void logIn(() => api.POST("/api/v1/login", { body: values }));
  }

  // Story 8.2: the demo site logs a visitor in as the demo Owner, with no password.
  function handleDemo() {
    void logIn(() => api.POST("/api/v1/demo/login"));
  }

  // Both buttons: send the request, then go on, or show the backend's errors.
  async function logIn(send: () => Promise<LoginReply>) {
    setBusy(true);
    setFieldErrors({});
    setGeneralError(null);
    try {
      const { data, error } = await send();
      if (data) {
        // The session cookie is set; go to the right first screen for what this User may do.
        router.replace(landingPath(data.permissions));
        return;
      }
      const errors = errorsForFields(error, FIELDS);
      if (Object.keys(errors).length > 0) {
        setFieldErrors(errors);
      } else {
        // Wrong password (401), too many tries (429), or log-in down (503): the backend's sentence.
        setGeneralError(error?.error.message ?? GENERAL_ERROR);
      }
    } catch {
      setGeneralError(GENERAL_ERROR);
    } finally {
      setBusy(false);
    }
  }

  function field(name: Field, label: string, props: { type: string; autoComplete: string }) {
    const error = fieldErrors[name];
    return (
      <div className="flex flex-col gap-2">
        <Label htmlFor={name}>{label}</Label>
        <Input
          id={name}
          name={name}
          type={props.type}
          autoComplete={props.autoComplete}
          value={values[name]}
          onChange={(e) => setValues({ ...values, [name]: e.target.value })}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${name}-error` : undefined}
          ref={(el) => {
            inputs.current[name] = el;
          }}
        />
        {error && (
          <p id={`${name}-error`} className="text-sm text-destructive">
            {error}
          </p>
        )}
      </div>
    );
  }

  return (
    // noValidate: the browser's own checks are off, so only the backend's messages show.
    <form noValidate onSubmit={handleSubmit} className="flex flex-col gap-5 rounded-lg border bg-card p-6">
      {field("email", "Email", { type: "email", autoComplete: "email" })}
      {field("password", "Password", { type: "password", autoComplete: "current-password" })}
      {generalError && (
        <p role="alert" className="text-sm text-destructive">
          {generalError}
        </p>
      )}
      <Button type="submit" disabled={busy}>
        {busy ? "Logging in…" : "Log in"}
      </Button>
      {/* type="button": it does not submit the form, so email and password are not sent. */}
      {demoOn && (
        <Button type="button" variant="outline" disabled={busy} onClick={handleDemo}>
          Demo log-in
        </Button>
      )}
      <p className="text-sm text-muted-foreground">
        New here?{" "}
        <Link href="/signup" className="font-medium text-foreground underline underline-offset-4">
          Create your Business
        </Link>
      </p>
    </form>
  );
}
