#include "mainwindow.h"
#include "ui_mainwindow.h"

MainWindow::MainWindow(QWidget *parent) : QMainWindow(parent), ui(new Ui::MainWindow)
{
    ui->setupUi(this);
    connect(ui->applyButton, &QPushButton::clicked, this, &MainWindow::applyForm);
}

MainWindow::~MainWindow() { delete ui; }

void MainWindow::applyForm()
{
    const QString state = ui->enabledCheck->isChecked() ? "Enabled" : "Disabled";
    ui->resultLabel->setText(state + ":" + ui->modeCombo->currentText());
}
