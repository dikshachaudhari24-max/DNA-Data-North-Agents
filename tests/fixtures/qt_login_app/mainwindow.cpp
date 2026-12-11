#include "mainwindow.h"
#include "ui_mainwindow.h"

MainWindow::MainWindow(QWidget *parent) : QMainWindow(parent), ui(new Ui::MainWindow)
{
    ui->setupUi(this);
    connect(ui->loginButton, &QPushButton::clicked, this, &MainWindow::authenticate);
}

MainWindow::~MainWindow() { delete ui; }

void MainWindow::authenticate()
{
    const bool valid = ui->usernameField->text() == "demo" && ui->passwordField->text() == "secret";
    ui->statusLabel->setText(valid ? "Welcome" : "Invalid credentials");
}
