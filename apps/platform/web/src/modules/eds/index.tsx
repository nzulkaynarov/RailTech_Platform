import { useLocation } from "react-router";

import { RequireAccess } from "../../app/RequireAccess";
import { ModuleRoutes } from "../ModuleRoutes";
import { matchSection } from "../registry";
import { ApprovalsScreen } from "./approvals/ApprovalsScreen";
import { ContractTemplatesPage } from "./contracttpl/ContractTemplatesPage";
import { DocumentsPage } from "./documents/DocumentsPage";
import { DraftsScreen } from "./drafts/DraftsScreen";
import { ImportsPage } from "./imports/ImportsPage";
import { InboxScreen } from "./inbox/InboxScreen";
import { MailScreen } from "./mail/MailScreen";
import { NewDocumentPage } from "./new/NewDocumentPage";
import { PaymentsScreen } from "./payments/PaymentsScreen";
import { ProjectsScreen } from "./projects/ProjectsScreen";
import { RegisterLetterPage } from "./register/RegisterLetterPage";
import { TasksScreen } from "./tasks/TasksScreen";

/**
 * Модуль EDS. «Входящие письма» (D1-3), «Все документы» (реестр и «Мои документы») и «Создать документ» (D1-5), «КП на одобрение»
 * и «На согласовании» (D1-4), «Проекты: договоры и акты» (D2-5) — настоящие экраны; остальные разделы пока заглушки каркаса.
 */
export function Component() {
  const location = useLocation();
  const match = matchSection(location.pathname, location.search);
  if (match?.module.code === "eds" && match.section.key === "inbox") {
    return (
      <RequireAccess rule={match.section.access}>
        <InboxScreen objectId={match.objectId} />
      </RequireAccess>
    );
  }
  if (match?.module.code === "eds" && match.section.key === "imports") {
    return (
      <RequireAccess rule={match.section.access}>
        <ImportsPage />
      </RequireAccess>
    );
  }
  if (match?.module.code === "eds" && match.section.key === "mail") {
    return (
      <RequireAccess rule={match.section.access}>
        <MailScreen objectId={match.objectId} />
      </RequireAccess>
    );
  }
  if (match?.module.code === "eds" && match.section.key === "mymail") {
    return (
      <RequireAccess rule={match.section.access}>
        <MailScreen objectId={match.objectId} own />
      </RequireAccess>
    );
  }
  if (match?.module.code === "eds" && match.section.key === "drafts") {
    return (
      <RequireAccess rule={match.section.access}>
        <DraftsScreen objectId={match.objectId} />
      </RequireAccess>
    );
  }
  if (match?.module.code === "eds" && match.section.key === "projects") {
    return (
      <RequireAccess rule={match.section.access}>
        <ProjectsScreen objectId={match.objectId} />
      </RequireAccess>
    );
  }
  if (match?.module.code === "eds" && match.section.key === "approvals") {
    return (
      <RequireAccess rule={match.section.access}>
        <ApprovalsScreen objectId={match.objectId} />
      </RequireAccess>
    );
  }
  if (match?.module.code === "eds" && match.section.key === "payments") {
    return (
      <RequireAccess rule={match.section.access}>
        <PaymentsScreen objectId={match.objectId} />
      </RequireAccess>
    );
  }
  if (match?.module.code === "eds" && match.section.key === "documents") {
    return (
      <RequireAccess rule={match.section.access}>
        <DocumentsPage />
      </RequireAccess>
    );
  }
  if (match?.module.code === "eds" && match.section.key === "register") {
    return (
      <RequireAccess rule={match.section.access}>
        <RegisterLetterPage />
      </RequireAccess>
    );
  }
  if (match?.module.code === "eds" && match.section.key === "tasks") {
    return (
      <RequireAccess rule={match.section.access}>
        <TasksScreen objectId={match.objectId} />
      </RequireAccess>
    );
  }
  if (match?.module.code === "eds" && match.section.key === "contracttpl") {
    return (
      <RequireAccess rule={match.section.access}>
        <ContractTemplatesPage />
      </RequireAccess>
    );
  }
  if (match?.module.code === "eds" && match.section.key === "new") {
    return (
      <RequireAccess rule={match.section.access}>
        <NewDocumentPage />
      </RequireAccess>
    );
  }
  return <ModuleRoutes />;
}
