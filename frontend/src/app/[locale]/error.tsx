"use client";

export default function ErrorPage({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <div className="rounded-xl border border-red-300 bg-red-50 p-6 text-red-800 dark:bg-red-500/10 dark:text-red-200">
      <p className="font-semibold">Something went wrong / Une erreur est survenue.</p>
      <p className="mt-1 text-sm opacity-80">{error.digest ? `Reference: ${error.digest}` : error.message}</p>
      <button onClick={reset} className="mt-4 rounded-md bg-red-600 px-3 py-1.5 text-sm text-white">
        Retry / Réessayer
      </button>
    </div>
  );
}
