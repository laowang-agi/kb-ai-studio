import CreationShell from '../features/creation/CreationShell';

type CreationViewProps = {
  workflowStep: number;
  setWorkflowStep: (step: number) => void;
};

export default function CreationView({ workflowStep, setWorkflowStep }: CreationViewProps) {
  return <CreationShell workflowStep={workflowStep} setWorkflowStep={setWorkflowStep} />;
}
