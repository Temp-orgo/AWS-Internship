import { UserPlus } from "lucide-react";
import { useState } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";

import { getErrorMessage } from "../api/client";
import { Alert } from "../components/Alert";
import { AppFooter } from "../components/AppFooter";
import { useAuth } from "../context/AuthContext";
import { USER_ROLES } from "../constants";
import { getRoleHomePath } from "../routes/RoleHomeRedirect";
import { getPasswordValidationState, isPasswordValid, getPasswordStrength } from "../utils/passwordValidation";
import { clearFieldError, fieldError, registerSchema, validateForm } from "../validation/forms";


export function Register() {
  const { register } = useAuth();
  const navigate = useNavigate();
  const [form, setForm] = useState({ full_name: "", email: "", password: "", confirmPassword: "", role: "candidate" });
  const [error, setError] = useState("");
  const [fieldErrors, setFieldErrors] = useState({});
  const [isLoading, setIsLoading] = useState(false);

  const { isAuthenticated, user } = useAuth();

  if (isAuthenticated) {
    const dashboardPath = user?.role === "hr" ? "/hr/dashboard" : "/candidate/dashboard";
    return <Navigate to={dashboardPath} replace />;
  }

  function updateField(field, value) {
    setForm((current) => ({ ...current, [field]: value }));
    setFieldErrors((current) => clearFieldError(current, field));
  }

  async function handleSubmit(event) {
    event.preventDefault();
    setError("");
    const validation = validateForm(registerSchema, form);
    if (!validation.data) {
      setFieldErrors(validation.errors);
      setError(validation.formError);
      return;
    }
    setFieldErrors({});
    setIsLoading(true);
    try {
      const user = await register(validation.data);
      navigate(getRoleHomePath(user.role));
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setIsLoading(false);
    }
  }

  const pwdState = getPasswordValidationState(form.password);
  const isPwdValid = isPasswordValid(form.password);
  const pwdStrength = getPasswordStrength(form.password);
  const passwordsMatch = form.password && form.confirmPassword && form.password === form.confirmPassword;

  const strengthColors = {
    None: "bg-zinc-200",
    Weak: "bg-red-500",
    Medium: "bg-yellow-500",
    Strong: "bg-green-500"
  };

  const getStrengthBarClass = (level) => {
    if (pwdStrength === "None") return strengthColors.None;
    if (level === "Weak") return strengthColors.Weak;
    if (level === "Medium" && (pwdStrength === "Medium" || pwdStrength === "Strong")) return strengthColors.Medium;
    if (level === "Strong" && pwdStrength === "Strong") return strengthColors.Strong;
    return strengthColors.None;
  };

  return (
    <div className="aesthetic-auth flex min-h-screen flex-col px-4 py-8">
      <div className="flex flex-1 items-center justify-center">
        <div className="aesthetic-auth-card w-full max-w-md p-6">
          <div className="mb-6 flex items-center gap-3">
            <div className="aesthetic-auth-mark p-3">
              <UserPlus className="h-5 w-5" />
            </div>
            <div>
              <h1>Create account</h1>
              <p className="text-sm text-zinc-500">Track applications and AI matches</p>
            </div>
          </div>
          {error && <div className="mb-4"><Alert>{error}</Alert></div>}
          <form className="space-y-4" onSubmit={handleSubmit}>
            <label className="block">
              <span className="text-sm font-medium text-zinc-700">Full name</span>
              <input
                value={form.full_name}
                onChange={(event) => updateField("full_name", event.target.value)}
                aria-invalid={Boolean(fieldError(fieldErrors, "full_name")) || undefined}
                className="mt-1 w-full rounded-lg border border-zinc-300 px-3 py-2 outline-none focus:border-zinc-900 focus:ring-2 focus:ring-zinc-200"
              />
              {fieldError(fieldErrors, "full_name") && <p className="mt-1 text-xs font-semibold text-rose-600">{fieldError(fieldErrors, "full_name")}</p>}
            </label>
            <label className="block">
              <span className="text-sm font-medium text-zinc-700">Email</span>
              <input
                type="email"
                required
                value={form.email}
                onChange={(event) => updateField("email", event.target.value)}
                aria-invalid={Boolean(fieldError(fieldErrors, "email")) || undefined}
                className="mt-1 w-full rounded-lg border border-zinc-300 px-3 py-2 outline-none focus:border-zinc-900 focus:ring-2 focus:ring-zinc-200"
              />
              {fieldError(fieldErrors, "email") && <p className="mt-1 text-xs font-semibold text-rose-600">{fieldError(fieldErrors, "email")}</p>}
            </label>
            <label className="block">
              <span className="text-sm font-medium text-zinc-700">Password</span>
              <input
                type="password"
                required
                value={form.password}
                onChange={(event) => updateField("password", event.target.value)}
                aria-invalid={Boolean(fieldError(fieldErrors, "password")) || undefined}
                className="mt-1 w-full rounded-lg border border-zinc-300 px-3 py-2 outline-none focus:border-zinc-900 focus:ring-2 focus:ring-zinc-200"
              />
              {fieldError(fieldErrors, "password") && <p className="mt-1 text-xs font-semibold text-rose-600">{fieldError(fieldErrors, "password")}</p>}
            </label>

            {form.password && (
              <div className="space-y-2 mt-2 p-3 bg-zinc-50 rounded-lg border border-zinc-200">
                <div className="flex gap-1 mb-2">
                  <div className={`h-1.5 flex-1 rounded-full ${getStrengthBarClass("Weak")}`}></div>
                  <div className={`h-1.5 flex-1 rounded-full ${getStrengthBarClass("Medium")}`}></div>
                  <div className={`h-1.5 flex-1 rounded-full ${getStrengthBarClass("Strong")}`}></div>
                </div>
                <p className="text-xs font-semibold text-zinc-700">Password strength: {pwdStrength}</p>

                <ul className="text-xs text-zinc-600 space-y-1 grid grid-cols-2">
                  <li className={pwdState.length ? "text-green-600" : ""}>✓ 8-64 characters</li>
                  <li className={pwdState.uppercase ? "text-green-600" : ""}>✓ 1 uppercase letter</li>
                  <li className={pwdState.lowercase ? "text-green-600" : ""}>✓ 1 lowercase letter</li>
                  <li className={pwdState.number ? "text-green-600" : ""}>✓ 1 number</li>
                  <li className={pwdState.specialChar ? "text-green-600" : ""}>✓ 1 special character</li>
                  <li className={pwdState.noSpaces ? "text-green-600" : ""}>✓ No spaces</li>
                  <li className={pwdState.notCommon ? "text-green-600" : "text-red-500"}>✓ Not common/weak</li>
                </ul>
              </div>
            )}

            <label className="block">
              <span className="text-sm font-medium text-zinc-700">Confirm Password</span>
              <input
                type="password"
                required
                value={form.confirmPassword}
                onChange={(event) => updateField("confirmPassword", event.target.value)}
                aria-invalid={Boolean(fieldError(fieldErrors, "confirmPassword")) || undefined}
                className="mt-1 w-full rounded-lg border border-zinc-300 px-3 py-2 outline-none focus:border-zinc-900 focus:ring-2 focus:ring-zinc-200"
              />
              {fieldError(fieldErrors, "confirmPassword") && <p className="mt-1 text-xs font-semibold text-rose-600">{fieldError(fieldErrors, "confirmPassword")}</p>}
              {form.confirmPassword && !passwordsMatch && (
                <p className="text-xs text-red-500 mt-1">Passwords do not match.</p>
              )}
            </label>

            <label className="block">
              <span className="text-sm font-medium text-zinc-700">Account role</span>
              <select
                value={form.role}
                onChange={(event) => updateField("role", event.target.value)}
                aria-invalid={Boolean(fieldError(fieldErrors, "role")) || undefined}
                className="mt-1 w-full rounded-lg border border-zinc-300 px-3 py-2 outline-none focus:border-zinc-900 focus:ring-2 focus:ring-zinc-200"
              >
                {USER_ROLES.map((role) => (
                  <option key={role} value={role}>
                    {role}
                  </option>
                ))}
              </select>
              {fieldError(fieldErrors, "role") && <p className="mt-1 text-xs font-semibold text-rose-600">{fieldError(fieldErrors, "role")}</p>}
            </label>
            <button
              type="submit"
              disabled={isLoading || !isPwdValid || !passwordsMatch}
              className="w-full rounded-lg bg-zinc-900 px-4 py-2.5 text-sm font-semibold text-white hover:bg-zinc-800 disabled:opacity-60"
            >
              {isLoading ? "Creating account" : "Create account"}
            </button>
          </form>
          <p className="mt-5 text-center text-sm text-zinc-600">
            Already registered? <Link to="/login" className="font-semibold text-zinc-950">Sign in</Link>
          </p>
        </div>
      </div>
      <div className="mx-auto w-full max-w-5xl">
        <AppFooter tone="auth" />
      </div>
    </div>
  );
}
