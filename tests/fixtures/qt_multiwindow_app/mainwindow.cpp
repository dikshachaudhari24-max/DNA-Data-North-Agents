#include "mainwindow.h"
#include "ui_mainwindow.h"
#include <QDialog>
#include <QLabel>

MainWindow::MainWindow(QWidget *parent) : QMainWindow(parent), ui(new Ui::MainWindow)
{
    ui->setupUi(this);
    auto *dialog = new QDialog(this);
    dialog->setObjectName("detailsDialog");
    auto *message = new QLabel("Details ready", dialog);
    message->setObjectName("dialogMessage");
    connect(ui->openDetailsButton, &QPushButton::clicked, dialog, &QDialog::show);
}

MainWindow::~MainWindow() { delete ui; }

void MainWindow::openDetails() {}
