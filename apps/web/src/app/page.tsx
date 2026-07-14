"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { RunSentryApp } from "@/components/run-sentry-app";

export default function Home() {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: 1 } } }));
  return (
    <QueryClientProvider client={client}>
      <RunSentryApp />
    </QueryClientProvider>
  );
}
