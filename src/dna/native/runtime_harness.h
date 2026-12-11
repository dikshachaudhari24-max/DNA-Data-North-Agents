#pragma once

#include <QJsonObject>
#include <QString>
#include <QWidget>

QWidget *dnaCreateApplication();
bool dnaExecuteScenario(const QJsonObject &scenario, QWidget *window, QString *error);
