-- Executed once by the postgres:16 container on first start (docker-entrypoint-initdb.d).
-- Database per service (spec 3.2). Names match the service folder; `agents` holds
-- orchestrator/agent state (approvals, memory, failed_work).
CREATE DATABASE identity;
CREATE DATABASE patient;
CREATE DATABASE doctor_staff;
CREATE DATABASE appointment;
CREATE DATABASE emr;
CREATE DATABASE lab;
CREATE DATABASE pharmacy;
CREATE DATABASE billing;
CREATE DATABASE bed_ward;
CREATE DATABASE notification;
CREATE DATABASE agents;
