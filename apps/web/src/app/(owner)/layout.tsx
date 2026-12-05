import { AppShell } from "@/components/shell";
import { AuthGate } from "@/lib/auth";

export default function OwnerLayout({ children }: { children: React.ReactNode }) {
  return (
    <AuthGate>
      <AppShell>{children}</AppShell>
    </AuthGate>
  );
}
