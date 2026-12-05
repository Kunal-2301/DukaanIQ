import { AdminShell } from "@/components/admin/shell";
import { AuthGate } from "@/lib/auth";

export default function AdminLayout({ children }: { children: React.ReactNode }) {
  return (
    <AuthGate platform>
      <AdminShell>{children}</AdminShell>
    </AuthGate>
  );
}
