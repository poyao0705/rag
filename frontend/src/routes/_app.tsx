import { Outlet, createFileRoute } from "@tanstack/react-router";
import Footer from "#/components/Footer";
import Header from "#/components/Header";

export const Route = createFileRoute("/_app")({
  component: AppLayout,
});

function AppLayout() {
  return (
    <div className="grid h-dvh grid-rows-[auto_minmax(0,1fr)_auto] overflow-hidden">
      <Header />
      <div className="flex min-h-0 min-w-0 flex-col">
        <Outlet />
      </div>
      <Footer />
    </div>
  );
}
